# Continuing Long-Running Work

After several rounds of investigation and edits, your transcript may contain
more detail than you need for the next action. A handoff lets you start a
shorter working transcript while keeping the original line of work available
for inspection or an alternate continuation.

This example was exercised with fresh CLI processes and a local
`qwen4-35b-a3b` model. The file and conversation are deliberately small
so you can follow the transitions without a large context window. Use your
own configured model; handoff wording and message IDs will vary.

## 1. Ask for a handoff and adopt it

In a disposable directory, create a file and a working transcript:

```sh
mkdir -p .toas
printf 'rate = 1.2\n' > rates.txt
cat > .toas/session.md <<'TRANSCRIPT'
## TOAS:USER

Check the example exchange rate.

## TOAS:ASSISTANT

The fixture rate should be 1.2. Continue by checking rates.txt.

## TOAS:USER

/compact
TRANSCRIPT
toas step > handoff.md
cat handoff.md
```

The transcript is a deliberately authored starting point. The handoff comes
from the model. Here are excerpts of the actual reply:

````markdown
## TOAS:ASSISTANT

### Handoff Summary

### Current Objective
Check a specific example exchange rate against the fixture rate. The expected fixture rate has been identified as **1.2**, and the next step is to verify it by inspecting the `rates.txt` file.

### Next Best Step
Read the contents of `rates.txt` to check the exchange rate against the expected fixture value of 1.2.

### Context to Preserve Verbatim

#### Files to Restore
```
$ cat AGENTS.md
$ cat rates.txt
```

#### Commands to Run
```
$ cat rates.txt
```
````

Check that your reply identifies the active objective, remaining work, and
at least one useful restoration read, here `$ cat rates.txt`. In the actual
reply the model also claimed the expected rate was confirmed despite it only
being stated in the authored conversation. Treat handoff claims as working
context; the read will establish the file's value.

Adopt the generated turn verbatim after `/compact`:

```sh
printf '\n' >> .toas/session.md
cat handoff.md >> .toas/session.md
toas history
```

The history output includes the original user and assistant messages,
`/compact`, and the handoff. Keep the complete ID on its final assistant
line. The handoff is recorded during compaction, and adopting its exact
content keeps the submitted transcript aligned to that recorded message.

## 2. Start a shorter working transcript

```sh
toas session continue --name verify-rate
```

The actual result was:

```json
{"status":"continued","accepted_name":"verify-rate","successor_path":".toas/session-verify-rate.md","predecessor_path":".toas/session.md","restoration_commands":4}
```

Open the reported successor path. It includes the session bootstrap prompt,
the compact command, the adopted handoff, and a new editable user turn.
The original transcript stays available. A configured seed and policy
overlay may appear according to your session's effective settings.

The staged reads in this run included `~/.toas/TOAS.md`, `AGENTS.md` and
two copies of the same file read. Review them. For this isolated example
replace just the final user turn with:

```markdown
## TOAS:USER

$ cat rates.txt
```

In a real repository, retain the governing instruction reads and any other
relevant context. The handoff's suggested commands are editable user intent;
review them before stepping.

Run the next step against the successor explicitly:

```sh
toas step --session .toas/session-verify-rate.md > restore.md
cat restore.md
```

The CLI first streamed raw `rate = 1.2` and then emitted the adoptable turn:

````markdown
## TOAS:USER

### RESULT [charlie.p1.o1 OK exec ...]

[OK] exec: exit=0
stdout:
```text toas-output kind=file source="cat rates.txt" potency=inert path=rates.txt block_id=ib_93bc9c4907d493b7
rate = 1.2
```
````

Adopt the rendered turn beginning at `## TOAS:USER` after the read. The
preceding raw terminal progress is already captured in its RESULT. If you
redirected the whole command output, leave that raw prefix out of the
transcript. For this known one-line read the following command adopts the
rendered turn and excludes the raw prefix:

```sh
printf '\n' >> .toas/session-verify-rate.md
sed -n '/^## TOAS:USER$/,$p' restore.md >> .toas/session-verify-rate.md
```

For arbitrary command output, inspect the result boundary before inserting.
Then append a fresh user turn:

```markdown
## TOAS:USER

Does the value match?
```

In Vim, use `:ToasContinue` after adopting the handoff, review the staged
reads in the opened buffer, and use `:ToasStep` to execute and insert their
result.

## 3. Check what the next model sees

Before invoking a model, inspect the actual generation request for your
edited successor:

```sh
toas step --session .toas/session-verify-rate.md --preview-request
```

In the example, the projected messages included the bootstrap instructions
and compact command, the assistant's handoff, and the final user content
with the restoration result (`rate = 1.2`) and the question. The original
pre-compaction dialogue was absent from that request.

The preview accepts the explicit working transcript path and includes the
unsubmitted user turn. Use `toas llm-input <head_id>` when inspecting
the corresponding recorded lineage instead.

## 4. Revisit the original line of work

Use the complete handoff ID from the history listing in step 1:

```sh
toas transcript <handoff_id>
toas session continue --handoff <handoff_id>
toas session continue --handoff <handoff_id> --name alternate
```

Replace `<handoff_id>` with the actual ID. Inspection displays the original
conversation through the selected handoff. The un-named continuation
previews the proposed successor; the named command creates another working
transcript with reads staged for review. You can pursue a different
approach there by editing its final user turn.

`toas heads` now shows the recorded handoff and the restoration-read
branch as two tips. Both are available to inspect, even though the
successor's model request was shorter. In this replay the predecessor
transcript remained byte-identical and the original journal bytes were
still the prefix of the expanded journal after both continuation operations.

For the full command contracts, policy restoration, spill retention and
Vim options, see [Compaction Projections](../compaction-projections.md).
