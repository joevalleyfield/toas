# Compaction Projections

TOAS treats compaction as a selectable working projection over durable message
history. It does not delete or rewrite source messages.

## Commands

`/compact` invokes the selected LLM with the versioned
`compaction/handoff_v2` prompt. It writes a projection message and a
`compaction_projection` record. Plain `toas step` emits the exact handoff
as a `TOAS:ASSISTANT` turn on stdout for you to adopt in the working
transcript. Then you can create a successor with
`toas session continue --name <session_name>` or Vim `:ToasContinue`.

`/compact --verbose` additionally projects the exact compaction prompt as an
ordinary `TOAS:USER` message before the generated handoff. The prompt therefore
remains visible to subsequent model input and to transcript inspection. The
default `/compact` path remains opaque.

`/abridge [--dry-run] [--threshold <n>]` is the former mechanical `/compact`.
It deterministically replaces large projected `RESULT` bodies with character
count placeholders. Existing uses of `/compact --threshold ...` must migrate to
`/abridge --threshold ...`.

## Adoption and History

An accepted assisted projection produces three durable facts:

- a user-facing projection message tagged with `provenance.source =
  "llm_compaction"`;
- its ordinary `llm_call` evidence, associated with that message;
- a `compaction_projection` record naming the selected projection message,
  source message IDs, source head, and prompt reference.

The selected projection message supplies the durable boundary used by
successor rotation and later context binding. The current transcript retains
its prior conversation plus the adopted handoff, while `events.jsonl`,
`toas history`, and `toas transcript` retain the uncompacted lineage. Config,
grants, queues, command context, workspace policy, and other non-message records
remain effective because the bind changes only conversational projection.

Re-running `/compact` projects the currently active working context. The prior
projection and its source chain remain inspectable.

## Handoff and Rehydration

The handoff includes the active objective, working state, plans, observations,
actions, change history, durable procedure updates, open questions, and one
immediately executable next step. Its final verbatim section includes:

- `#### Files to Restore` lists editable reads. Use a narrow command such as
  `$ sed -n '12,30p' notes.md` or `$ rg -n 'pattern' notes.md` when a slice or
  symbol scan is enough. Use `$ cat <filename>` for small files and governing
  documents that the successor needs in full.
- `#### Commands to Run` lists editable `$ <command>` entries.

The handoff prompt asks for `$ cat AGENTS.md` when that file governs the
workspace. With `toas session continue`, TOAS stages the reads as editable
commands. Review the successor's USER turn and step it when ready.

In the staged turn, TOAS:

- Stages `$ cat ~/.toas/TOAS.md` first when the user instructions exist, then
  stages workspace `AGENTS.md`. The shell expands `~` when you step the
  successor.
- Preserves targeted `sed`, `head`, `tail`, `rg`, and `grep` reads from the
  handoff. Existing workspace files get a comment with full-file line, word,
  and byte counts to help you judge the source's size.
- Applies structural compactors to eligible `cat` entries when
  `session.restoration_compaction = true`. Both governing files retain their
  full-file reads. Configure per-extension templates under
  `[session.restoration_compactors]`, such as
  `py = 'rg -n -A3 "def |class |import" {file}'`. Use `py = ""` to disable
  that extension's compactor or set `session.restoration_compaction = false`
  to disable all restoration compactors.

## Explicit Vim Successor Continuation

After a successful `/compact`, `:ToasContinue` (default `<leader>r`) prepares a
small successor transcript for the same logical line of work. The action asks
the runtime for a deterministic date-and-objective name, offers that name for
editing, and does nothing when the edited value is empty. On acceptance it
opens the collision-safe successor path in Vim.

Continuation preserves an opening `TOAS:SYSTEM` prompt and an explicit
opening `TOAS:USER` seed, including one immediately after SYSTEM. Paste
the output of `toas prompt code-fences` or `toas prompt default` into a
USER turn and edit the prose freely. Keep the role and action-lane headings
and, for code fences, the `Running code` heading. TOAS refreshes the generated
tool inventory between `TOAS TOOL DEFINITIONS` and `Text-callable action lane`
using the current capabilities and shell grants. Keep personal edits outside
that section.

For a custom USER seed, start the turn with `### TOAS SEED` on its own line.
Use inert fences for examples. Questions, operator commands, shell commands
and executable plans do not become seeds. A later stepped USER `/prompt`
selection replaces the USER seed on that branch. A CONTROL preview leaves
the selection alone. With no explicit seed or selection, continuation uses
`session.bootstrap_prompt_ref` as it does for a blank session.

By default the successor
retains a directly preceding concept graph, the compaction command and its
assistant handoff, and later turns. Restoration entries are staged as
editable `$ ...` command text in a user turn after the handoff. Review
that turn before stepping it. Applicable settings, shell grant changes, and
workspace scope at the selected handoff appear in an editable policy overlay.
Workspace roots are carried as absolute `/workspace` declarations, including
removing the default root when the selected scope excluded it. Review the
declarations before stepping. Historical successor authority follows the
submitted successor transcript. For a successor created before workspace
scope overlays were supported, regenerate it from the recorded handoff or
add the intended workspace declarations explicitly. Retained turns after
the handoff can still change the policy.

Once Vim opens the new transcript, review it and step it when you're ready.
You can still open the old transcript. To make another short transcript
later, run `/compact` again and press `<leader>r`.

The transition appends one `session_successor` relationship naming the
predecessor and successor paths, resolved seed reference, and continuation
parent message. `seed_prompt_ref` identifies the selected template or uses
`transcript/system` or `transcript/user` for a literal prompt. For a pair
it identifies the USER seed. The first ordinary successor step synchronizes the
successor messages. A later `/compact` followed by another explicit
continuation repeats the same lifecycle. Rotation requires an explicit
continuation request.

When you return to a successor after stepping a sibling, ordinary step
reuses a uniquely better matching prefix from the submitted transcript.
The successor relationship records creation provenance. A default successor
whose first step matches no turns starts at the virtual root. An explicit
historical successor starts from its recorded handoff when there is no
accepted successor prefix.

Rotation safety is conservative:

| State | Result |
| --- | --- |
| predecessor ends in a valid `/compact` handoff at a safe boundary | continuation may proceed |
| generation/run is active or cancelling | refuse without mutation |
| execution queue is pending, running, blocked, or awaiting approval | refuse without mutation |
| predecessor is missing or lacks the transcript-local handoff in default continuation | refuse without mutation |
| predecessor hint is outside the workspace | refuse without mutation |
| explicit handoff ID cannot be resolved to a recorded handoff in the workspace's active journal | refuse without mutation |
| name prompt is cleared | cancel without creating or selecting a successor |
| successor filename already exists | choose the next numeric suffix; never overwrite |
| durable journal transition fails | remove the prepared successor and retain the predecessor selection |

The CLI offers the same continuation. Omit `--name` to print a suggested
name and path.

```text
toas session continue [--handoff <message_id>] [--predecessor <transcript_path>] [--name <session_name>] [--ignore-preceding-graph] [--exclude-tail]
```

Default continuation scans the predecessor transcript for its latest handoff
and uses the current journal lineage for the recorded parent. In this mode,
`--predecessor` chooses the source transcript and `--exclude-tail` trims
turns after the chosen handoff.

### Session environments

Named profiles can be defined in config under `[[shell.environment.profiles]]`
and activated via `[shell.environment] active = [...]` across global, user,
and workspace config layers, or per session in a USER turn with `/env use`.
Matching profile names or normalized `[[shell.environment.bindings]]` selectors
in higher layers override lower layers without discarding distinct entries from
other layers.

Use a USER turn to activate a named profile, put a public DLL directory first
on PATH, retain a cache location, and remove an inherited variable.

```markdown
## TOAS:USER

/env use boost
/env path prepend "C:\Program Files\Boost\bin"
/env set UV_CACHE_DIR 'D:\build cache'
/env unset OLD_CACHE
/env show
```

`/env list` (or `/env profiles`) lists available profiles, active selections, and
effective sources without values. `/env use NAME [--scope session|workspace|user]`
and `/env unuse NAME [--scope session|workspace|user]` select or deactivate a
configured profile for the current session or persist that selection to the
workspace or user config file. `/env path append DIRECTORY` adds a
lower-priority entry. Quote a single directory containing spaces. Windows
accepts native path separators and MSYS drive paths such as `/c/Boost/bin` in
path declarations, normalizes env variable keys case-insensitively, and
deduplicates PATH entries case-insensitively. Use single quotes for literal
backslashes in `/env set` values. Each declaration applies to subsequent
commands in order. Fenced examples are inert.

`/env show` reports active profiles, session changes and winning scopes before
executable bindings. It hides variable values and displays directory additions.
The default launch order starts with host and call-local settings, then user,
workspace and session profiles, followed by session `/env` variable and PATH
edits. A later PATH assignment drops earlier PATH entries before applying
its own additions. With `[shell.environment] mode = "replace"`, TOAS starts
with an empty environment, applies the selected profiles and ignores session
variable and PATH edits. Session profile selection still applies.

`[[shell.environment.bindings]]` are candidates until launch. TOAS matches
the outer executable, such as the shell for a script or the first argument of
direct `exec`. Matching `family:<stem>` then `exact:<path>` bindings apply last.
A binding with `mode = "replace"` clears earlier settings before applying its
profile. TOAS preserves `TOAS_DELEGATED_WORKER` for delegated workers.
Automatic inline shells use non-login `-c` mode when a profile or session edit
changes PATH. Explicit runtime settings retain their selected flags.

The read-only model tool `env` accepts only `action: list` or `action: show`.
It hides paths, values and source locations. Use `list` to find available
profiles and `show` to see the effective settings for the current execution
scope. The view follows the same selection and accepted changes as the
next launch. Policy-gated execution and contexts without a resolved scope
refuse inspection. Profile activation stays in USER turns.

Continue after adopting `/compact`. The successor puts active session profile
choices (`/env use` and `/env unuse`), effective PATH edits, and unsets in the
policy overlay before restoration, and strips carried session profile toggles
from pre-handoff replay turns. A raw `/env set` becomes an editable
`/env inherit KEY MESSAGE_ID` reference to the exact source declaration. Only the
registered successor in this workspace can use its approved references. Remove a
declaration to drop it, or replace it with a new `/env set`. A missing source,
missing profile definition, unrecorded edit, or copied transcript may leave an
unresolved reference or selection; replace, configure, or remove that line
before stepping. An explicit `--handoff` uses the recorded branch.
`--exclude-tail` keeps the selected environment and omits restoration commands.
In either case, review the overlay before executing the first command.

The original authored value remains visible in the predecessor transcript
and journal. Generated references, `/env show` and ordinary model input
omit the value. PATH declarations are public in the overlay. Avoid secrets
in transcript commands and their output.

### Continue from a recorded handoff

Find the complete assistant message ID of a `/compact` handoff in
`toas history` or `toas graph`. Inspect the recorded turn with
`toas transcript <message_id>`, then preview and create the successor in
that workspace.

```text
toas session continue --handoff <message_id>
toas session continue --handoff <message_id> --name older-branch
```

The preview and creation both report the resolved ID. The successor inherits
the selected handoff's replay, effective session policy, and model selection.
When the selected handoff belongs to a historical successor, its opening
starts after that successor's recorded parent.
The replay stops at that handoff. Restoration reads are staged for review.
An optional `--predecessor` supplies a path within the workspace for directory,
title, and newline style. If the file is absent, continuation can still use
the journal and create the successor in that directory. Without a hint, the
CLI uses the configured transcript location.

In Vim, use `:ToasContinue --handoff <message_id>`. The current buffer path
supplies the presentation hint. The name prompt shows the handoff ID, and Vim
opens the new transcript after creation.

After a successful default continuation, TOAS can remove scratch spills referenced
only by the predecessor and unreferenced scratch spills older than 14 days.
It protects spill references in the successor and other current working
transcripts, including configured and bound paths and `.toas/session*.md`.
The predecessor can still be selected afterward. Regenerate or restore an
expired input spill before stepping a USER executable fence that names it. A
USER fence with a missing spill input can fall through to a model request.

Automatic `events.jsonl` rollover leaves your transcript file in place.

## Failure Contract

Transport failure or a non-message response yields an explicit
`[ERROR] compact: ...` result. Transport-level failed `llm_call` evidence
remains available through the normal model boundary. A string response is
recorded as the handoff. Review its headings and restoration entries before
continuing.

The same command path is used for native chat-message and `single_user_blob`
transports; request shaping remains owned by the existing model invocation
contract rather than by compaction.
