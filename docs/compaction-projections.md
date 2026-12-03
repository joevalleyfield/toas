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

- `#### Files to Restore`, rendered as editable `$ cat <filename>` commands
- `#### Commands to Run`, rendered as editable `$ <command>` entries

When `AGENTS.md` governs the workspace, the prompt requires `$ cat AGENTS.md`
even if it would otherwise be omitted. TOAS records this recipe but does not
execute it implicitly; restoration remains direct, visible operator-controlled
manipulation.

## Explicit Vim Successor Continuation

After a successful `/compact`, `:ToasContinue` (default `<leader>r`) prepares a
small successor transcript for the same logical line of work. The action asks
the runtime for a deterministic date-and-objective name, offers that name for
editing, and does nothing when the edited value is empty. On acceptance it
opens the collision-safe successor path in Vim.

The successor begins with the configured seed prompt. By default it
retains a directly preceding concept graph, the compaction command and its
assistant handoff, and later turns. Restoration entries are staged as
editable `$ ...` command text in a user turn after the handoff. Review
that turn before stepping it. Applicable shell grant changes appear in a
visible policy overlay.

The transition appends one `session_successor` relationship naming the
predecessor and successor paths, resolved seed reference, and continuation
parent message. The first ordinary successor step then synchronizes the
successor messages. The graph keeps one lineage and one head; only the small
Vim buffer moves forward. A later `/compact` followed by another explicit
continuation repeats the same lifecycle. TOAS never continues the visible
transcript because of size or time pressure.

Rotation safety is conservative:

| State | Result |
| --- | --- |
| predecessor ends in a valid `/compact` handoff at a safe boundary | continuation may proceed |
| generation/run is active or cancelling | refuse without mutation |
| execution queue is pending, running, blocked, or awaiting approval | refuse without mutation |
| predecessor is missing, outside the workspace, or lacks the transcript-local handoff | refuse without mutation |
| name prompt is cleared | cancel without creating or selecting a successor |
| successor filename already exists | choose the next numeric suffix; never overwrite |
| durable journal transition fails | remove the prepared successor and retain the predecessor selection |

The CLI offers the same continuation. Omit `--name` to print a suggested
name and path.

```text
toas session continue [--predecessor <transcript_path>] [--name <session_name>] [--ignore-preceding-graph] [--exclude-tail]
```

With multiple handoffs, continuation scans the predecessor transcript for the
latest handoff. `--predecessor` chooses the source file, while the successor
record takes its parent from the current journal lineage. `--exclude-tail`
trims turns after the chosen handoff.

To inspect an earlier handoff without selecting a different lineage, use
`toas transcript <message_id>`. Saving that projection and using it as the
predecessor can render the older handoff while linking the successor to the
newer lineage. To continue on the older branch, save the projection to a
separate transcript and append a `## TOAS:USER` turn containing `/pwd`.
Run both commands from the workspace root without stepping another branch
between them.

```text
toas step --session .toas/older.md
toas session continue --predecessor .toas/older.md --name older-branch
```

The explicit step establishes the continuation's parent on the older branch
and keeps the original transcript file intact. Take the first step in the
successor before stepping another branch. If a different branch becomes
current first, the saved parent may be outside that lineage and the first
successor step can attach elsewhere.

This transcript lifecycle is separate from automatic `events.jsonl` segment
rollover. Journal rollover is storage hygiene; `:ToasContinue` is an explicit
operator projection transition.

## Failure Contract

Transport failure or a non-message response yields an explicit
`[ERROR] compact: ...` result. Transport-level failed `llm_call` evidence
remains available through the normal model boundary. A string response is
recorded as the handoff. Review its headings and restoration entries before
continuing.

The same command path is used for native chat-message and `single_user_blob`
transports; request shaping remains owned by the existing model invocation
contract rather than by compaction.
