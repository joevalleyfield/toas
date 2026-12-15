Filed as: 261205-subchannel-frontier-targeting-for-step-and-llm-input
FKA:
AKA: subchannel frontier targeting for step and llm-input
Legacy index:

keywords: active, feature, subchannel, runtime, step, llm-input

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-transcript-channel-block-parsing-and-rendering`; `261205-graph-native-channel-side-branch-storage-and-lineage`

# Subchannel frontier targeting for step and llm-input

## Intent

Route open ## TOAS:CHANNEL frontiers in step and llm-input through existing runtime turn-cadence and projection seams.

## Context & Motivation

Implements **R3** and **D4** (`toas llm-input` inspection parity) from `261205-inline-transcript-subchannels`.

Before implementing, audit `src/toas/runtime/step_runtime.py`, `src/toas/runtime/step_context_runtime.py`, `src/toas/runtime/step_generation_runtime.py`, and the `llm-input` CLI view path so open-channel frontiers route through the existing `step` and `llm-input` pipelines rather than introducing a separate step loop.

Parse the document with the existing transcript parser. Match the
authored channel occurrence before aligning its inner turns. Share the
ordered authored sidebar turns between reconciliation and request
projection. Profile-specific help or main context can be added to the
request without changing the append parent.

## In Scope

- [x] Detect an open `## TOAS:CHANNEL` at the transcript frontier and route `step` through the existing turn cadence using scoped `### TOAS:*` markers:
  - `### TOAS:USER` (or unadorned preamble) → run inference and append `### TOAS:ASSISTANT`.
  - Non-tool-calling `### TOAS:ASSISTANT` → append blank `### TOAS:USER`.
- [x] Ensure `step` on a main-thread frontier ignores closed `## TOAS:CHANNEL ...` blocks (closed stays sealed).
- [x] Route `toas llm-input` to project the active open channel when the frontier is inside one (human-friendly counterpart to `--preview-request`).

## Out of Scope

- Channel-native tool calling inside `### TOAS:ASSISTANT` (deferred to a follow-on once basic inference cadence works).
- Explicit `continue=` composition across intervening main turns.
- Rich `help` progressive-disclosure references and `meta` projection presets (`261205-help-and-meta-subchannel-projection-profiles`).

## Acceptance Criteria

1. `toas step` and `toas llm-input` transparently target an open `## TOAS:CHANNEL` frontier and ignore closed channels when on the main thread.
2. Targeted runtime/CLI tests achieve 100% coverage on modified/added code.
3. Preview and inference use the same request projection. Assert the
   authored side turn order and the resulting append parent separately.
   Adjacent USER turns can coalesce in the request.

## Closed channel source lookup

Fixed on 2026-12-10. The directive extractor now uses the parsed main
frontier's authored line positions and the shared Markdown fence and inert
region scanner. It removes selected lines without searching for flattened
turn content in the raw buffer.

To reproduce, write this as `.toas/session.md` in a fresh temporary
workspace and run `TOAS_RPC_MODE=off toas step --offline`:

```markdown
## TOAS:USER

/pwd
/step
## TOAS:CHANNEL sidebar
### TOAS:USER
/pwd
/step
## /TOAS:CHANNEL
```

Baseline `23239312` printed a pwd RESULT plus `[STEP] budget: 1`, and
appended two command pairs with a durable USER body of `/pwd\n/step`.
Placing the closed block between the two main lines reproduced the same gap.
With the fix, closed blocks before, between, and after those lines all
matched the channel-free control: one pwd RESULT, one command request/result
pair, and durable USER content of `/pwd`. Fresh CLI processes preserved the
authored file and previous journal bytes across all fixtures.

A separate replay used the main body `/pwd` followed by a Markdown text
fence containing `/step 3`. At baseline the extractor stripped the fenced
line and allowed a later inference attempt. The fix printed the pwd RESULT
with no inference and kept the complete authored body in the durable USER
record. An extractor assertion also verified that removing an otherwise
empty CONTROL containing a closed channel preserves the closed block,
including its CRLF line endings.

Full `scripts/check.sh`: 4,536 passed, nine skipped, 100% statement
coverage, 17 acceptance cases, Ruff, and mypy.

For active-channel routing, the baseline refuses before dispatch and
leaves the working file and journal intact. No-arg `toas llm-input` still
shows the previously persisted main lineage. These are the baseline
behaviors pending the planned routing work after durable channel lineage.

## Fresh-channel input inspection

At `06c64249`, unqualified `toas llm-input` and `--envelope` both print
the persisted main lineage while an open sidebar contains a draft.

The new draft view applies to a fresh open channel with no history
selector. Its ordered working turns are the preamble as USER, when present,
then the parsed inner turns. It passes that sequence to the existing model
input projector. Packet inspection is scoped to those turns. The selected
surface or configured session path supplies the draft.

To reproduce, put this in the working transcript and run `toas llm-input`
and `toas llm-input --envelope`:

```markdown
## TOAS:USER
Main draft
## TOAS:CHANNEL sidebar
Initial question
### TOAS:USER
More detail
### TOAS:ASSISTANT
Possible answer
### TOAS:USER
Follow-up
```

Both show USER `Initial question\n\nMore detail`, ASSISTANT
`Possible answer`, then USER `Follow-up`. Neither edits the transcript
or journal, including when there is no journal. Closing the sidebar
restores the default hot history view. An explicit anchor or `--sources`
still selects durable history. A malformed channel reports the parser
diagnostic. An ordinary malformed main turn retains the history view.
A `continue=` channel reports that draft inspection is pending.

Fresh local and daemon-backed CLI processes agreed, including a selected
surface whose path differed from the default transcript. Direct RPC
returned `op_error` for a malformed channel and for `continue=`; the
daemon kept serving requests. The CRLF draft and journal were byte-identical.
The scratch replay is `/private/tmp/toas-frontier-engineer-01a24728.py`.

This is standalone draft inspection. Step routing, model request parity,
resumed and profile-specific projections, and the closed-channel
directive-source case remain open. Wire the basic step cadence through
the existing step path and verify that one ordered turn sequence feeds
both reconciliation and generation. Carry parser diagnostics and the
closed-channel acceptance case into that work.

Seven new CLI cases failed on the baseline and passed with the new view.
The full gate passed 4,374 tests, nine skips, 100% statement coverage with
zero missing files, 17 acceptance scenarios, Ruff, and mypy.

The PM replayed nine separate CLI processes against the integrated change.
A configured CRLF draft produced the expected turn order in both views.
Closing the channel, selecting main or side anchors, and selecting hot
history all returned durable views. Malformed and continued channels
returned diagnostics. A fresh draft worked before journal creation.
Transcript and journal byte checks passed. The replay and captured output
are in `/private/tmp/toas-frontier-pm-01a24728-verify.py` and
`/private/tmp/toas-frontier-pm-01a24728-integrated.log`.

## Open-channel identity across steps

At `057b8224`, `llm-input --envelope` reads this draft as one USER
message without creating a journal:

~~~markdown
## TOAS:USER

MAIN DRAFT

## TOAS:CHANNEL sidebar id=notes

Describe this idea.
~~~

In separate clean temporary workspaces, use this draft as
`.toas/session.md` and run `TOAS_RPC_MODE=off toas step` and
`TOAS_RPC_MODE=off toas step --preview-request`. Both exit 1 at the
main-only directive extractor with the active-channel diagnostic and
empty stdout. Both touch an empty journal before refusing. The result is
the same if an inner ASSISTANT turn has already been adopted. A malformed
channel gets its parser diagnostic. File bytes were unchanged in all
cases. Removing `id=notes` does not affect basic draft inspection.

### Minimal writer replay

From a checkout with TOAS installed, run this against a new journal:

~~~python
from pathlib import Path
from tempfile import TemporaryDirectory

from toas.graph import list_heads, read_log, write_projected_channel_turns

user = {"role": "user", "content": "Describe this idea."}
answer = {"role": "assistant", "content": "A useful answer."}
edit = {"role": "assistant", "content": "A different answer."}
followup = {"role": "user", "content": "Can you give an example?"}

with TemporaryDirectory() as scratch:
    path = Path(scratch) / "events.jsonl"

    def write(turns, head=None):
        return write_projected_channel_turns(
            str(path), channel="notes", kind="sidebar",
            projected_turns=turns, continue_from=head,
        )

    first, = write([user])
    assert first["parent"] == "n0"
    before = path.read_bytes()
    try:
        write([user, answer])
    except ValueError as error:
        assert str(error) == "channel already exists: notes"
    else:
        raise AssertionError("reused fresh ID should refuse")
    assert path.read_bytes() == before

    second, = write([user, answer], first["id"])
    assert second["parent"] == first["id"]
    changed_answer, = write([user, edit], second["id"])
    assert changed_answer["parent"] == first["id"]
    assert path.read_bytes().startswith(before)
    assert {h["id"] for h in list_heads(read_log(str(path)), channel="notes")} == {
        second["id"], changed_answer["id"],
    }
    before = path.read_bytes()
    try:
        write([user, edit, followup], changed_answer["id"])
    except ValueError as error:
        assert str(error) == "channel has multiple heads: notes"
    else:
        raise AssertionError("ambiguous channel should refuse")
    assert path.read_bytes() == before
~~~

The same `id=notes` header and channel turns can be supplied by the same
open block, a second block in the same buffer, or a copied buffer in the
same workspace. The parser can see duplicate declarations in a single
buffer. The journal writer receives the ID, kind and ordered turns, and
has no buffer or block identity. For unnamed blocks, identical projected
turns give no durable signal about whether a block is new or already in
use. An ordinal, source position or content hash would change meaning
when text is edited, reordered or copied.

### Assertions from the writer replay

The ID-based calls below describe the existing public writer and its
limits. The executable slice uses authored occurrences and side-prefix
matching.

| State | Check at the public boundary | Current result |
| --- | --- | --- |
| Named or unnamed fresh draft, request inspection | `preview.messages == wire.messages` for the same draft and model settings, and `not journal.exists()` when starting without history | `llm-input --envelope` projects the draft; step preview refuses and creates an empty journal. |
| Named fresh USER step | `new_side[0].parent == "n0"`, `authored_prefix == reconciled_prefix`, `assistant.parent == user.id`, and exactly one model request | Step refuses before inference. Writer replay confirms virtual-root parent. |
| Same named block, adopted ASSISTANT then new USER | After assistant step, `model_calls == 0` and stdout parses as one empty inner USER; after editing that heading and stepping again, `appended_user.parent == assistant.id` | Parser retains the blank USER. Step refuses both frontiers. A second fresh writer call refuses the ID; an observed unique head permits append and an identical projection appends nothing. |
| Authored edit after first inference | `new_assistant.parent == last_matching_side_id`, `journal_after.startswith(journal_before)`, and the next step can continue the edited lineage | The edit branches correctly. The next observed-head write refuses because both branch tips count as heads. |
| Repeated or copied identifiers | Same-buffer duplicate declaration fails before dispatch; behavior for a copied buffer follows the selected namespace contract | Both parse and yield the same writer inputs as the original block. No ownership check currently distinguishes buffers. |
| Existing ID only in a sealed segment | Refuse an unresolved sealed continuation without reusing its ID and without dispatch, or apply an explicitly scoped rollover contract | Writing a 1.1 MB channel turn then calling `maybe_seal_hot_journal(configured_limit_mb=1)` leaves one logical side head. The hot writer refuses the old observed head with `channel not found: notes` and accepts a second same-ID fresh write under `n0`. |
| Absent or stale selection under interleaving | On stale selection, `journal_after == journal_before`; rejected dispatch publishes no assistant output or tool facts | The writer refuses a stale observed head. No model or editor lifecycle is wired yet. |
| Existing main history and closed channel with duplicated `/pwd` plus `/step` | `main_views_after == main_views_control` for side work, and `closed_channel_bytes_after == closed_channel_bytes_before`; main command counts equal the no-channel control | The [main-thread regression](#closed-channel-source-lookup) now verifies one result and one command pair, with authored and prior journal bytes preserved. Recheck main-view parity when sidebar stepping lands. |

### Ready slice for unnamed channels

Route a fresh unnamed sidebar through USER inference, reply adoption,
blank USER staging, and follow-up. Use full transcript alignment to
identify its occurrence and sidebar LCP to reuse its matched turns and
branch on edits. An edited branch can continue when its prefix matches
farther than its sibling's. A tie on the same append parent can proceed.
Use a documented predictable choice or a visible ambiguity when tied
candidates imply different parents.

Exercise two unnamed blocks with identical openings. Edit a reply in the
second and verify a new step follows the edited branch. Then edit an
earlier turn that changes the attachment's graph parent and verify that an
unchanged descendant is rebased where applicable. Force rollover and check
the next step's parent, the old lineage's readability, and unchanged
main-thread request content when only sidebar text changes. Carry forward the
matched elements touched by full alignment. The old and new sources both
allocated `n1` in the replay, so cross-source references need qualification
or remapping. Recheck the chosen parent under the journal lock.

Verify a fresh local process per action, then repeat
with a selected daemon/editor buffer that has different text from disk.
Include previews, refusal without journal creation, byte-prefix journal
checks, model failure or cancellation and retry, and stale observed heads
between inference and append. Check tool-like inner text stays inert in
this basic cadence. Leave continuation composition and closed-channel
source-span repair in their own acceptance slices.

Baseline replay and output are in
`/private/tmp/toas-channel-lifecycle-01a24837.py` and
`/private/tmp/toas-channel-lifecycle-01a24837.log`. Independent PM writer
replay: `/private/tmp/toas-cycle-01a24837-identity-pm.py` and
`/private/tmp/toas-cycle-01a24837-identity-pm.log`.

The 11 focused graph and CLI channel tests pass. The PM ran the full
check on the identical runtime: 4,374 passed, nine skipped, 100% coverage,
17 acceptance scenarios, Ruff, and mypy. The full log is
`/private/tmp/toas-cycle-01a24837-pm-check.log`.

### Request and reply boundaries for sidebar stepping

At `1d3e9c50`, put this draft in a clean fixture's `.toas/session.md`:

~~~markdown
## TOAS:USER

Main conversation

## TOAS:CHANNEL sidebar

### TOAS:USER

```text
/model select fixture-missing
```
~~~

With `TOAS_RPC_MODE=off`, `toas llm-input --envelope` shows the side USER
and fenced text literally and creates no journal. `toas step --preview-request`
refuses the active channel and leaves an empty journal. Both leave the
authored file byte-identical, including CRLF. The CLI currently refuses
before calling the generation planner.

Directly supplying the ordered side turns to the ordinary
`resolve_model_invocation` seam reproduces a second gap. With an
`OperatorConfig()` and a fixture base model, it raises
`active model target unavailable: fixture-missing` for the example above.
It also does so when that line is an unfenced USER message, preamble, or
earlier ASSISTANT message. A final USER line `/model fixture-alt` silently
selects `fixture-alt`. Plain prose leaves the model selection unchanged.
The ordinary planner scans turn content for runtime selection independently
of frontier dispatch. Passing explicit projected `request_messages` and a
separate empty selection history preserved the fixture model and every side
message in all six cases. This isolates the seam in the fixture. Production
still needs to thread the effective policy context and prove provider
request parity. Explicit request messages also bypass native advertisement.

A second probe built an assistant artifact with ordinary
`GenerationRunner.build_artifacts`, inserted it into the parsed open
document, rendered it, and reparsed. The answer contained a literal
`## /TOAS:CHANNEL`, which the renderer escaped correctly. With compact
or inline telemetry, the generation artifact supplied
`## TOAS:ASSISTANT <telemetry>` as its explicit marker. The channel
renderer kept the outer marker, and the parser refused adoption because
the open channel was unclosed at the new outer turn. Off and comment
styles round-tripped the answer inside the sidebar. Scoped reply rendering
must handle telemetry when it emits an adoptable turn.

Pre-edit assertions for the routing slice, in addition to the parent and
rollover checks above:

| State | Assertion | Baseline path or gap |
| --- | --- | --- |
| Fresh USER prose, preamble, quoted selector, or prior assistant selector | `preview.messages == provider_request.messages == expected_side_messages`; for literal selectors, `preview.model == provider_request.model == selected_fixture_model` | Draft projection passes. Step preview refuses; direct ordinary planning interprets selector text. |
| Supported reply rendering with off, inline, compact, or comment telemetry | After appending stdout, `parsed.active_channel.turns[-1]["role"] == "assistant"` and content equals the literal reply | Ordinary decorated artifact round-trips off/comment. Compact/inline produce an outer marker. |
| Assistant adopted, blank USER staged, then filled | The assistant step has zero provider requests. The filled USER's durable parent is the adopted assistant, even when an unadopted generated sibling exists. | Flat parse refuses. Existing channel writer accepts only one observed tip. |
| Malformed, unsupported, or tied across distinct append parents | No provider call, transcript write, message or tool fact, or assistant output. Preview follows the same target decision and leaves the journal untouched. See the async audit decision below. | CLI touches the journal before parse; writer rejects multiple tips before writing. |
| Side prefix edited, target changed after inference, or selected parent sealed | Prior segment bytes stay intact. The committed reply refers to the source-qualified parent chosen from the authored prefix, or the invocation visibly refuses append. | Earlier writer replay covers branching and sealed-only refusal. Locked occurrence selection and cross-segment carry remain open. |
| Selected buffer supplied via local stdin or daemon/editor, including CRLF | Compare request and parent with the disk-control replay. Side-only changes leave the default main input and durable main head unchanged. | Draft inspection transport checks pass. Step routing is unexercised. |
| Model failure, cancellation, and retry | No fabricated assistant, no history rewrite, and a fresh retry derives its parent from the submitted turns. | Ordinary generation writes failure audit separately; sidebar cancellation and retry remain unexercised. |

Apply the state-assertion-fix-gate before changing dispatch or persistence.
Use the append, editor submission, and retry evidence below to review the
assertions with the operator before changing runtime. Then use the same scoped request plan for both preview and step.
No runtime or test code changed during this replay.

Six planner cases and four reply-rendering cases passed the baseline
assertions. The 21 channel-focused cases in `tests/test_transcript.py`
and `tests/test_cli.py` also passed. Scratch captures and fixtures are
`/private/tmp/toas-pm-dec06.L3xDZy/sidebar-planner-replay.{py,log}` and
`/private/tmp/toas-pm-dec06.L3xDZy/sidebar-render-replay.{py,log}`.

The PM replayed all ten probes after integrating the findings. For a
standalone reproduction of the reply boundary, run this from the checkout
with `uv run python`:

```python
from toas.transcript import parse_transcript_document, render_transcript

doc = parse_transcript_document("## TOAS:CHANNEL sidebar\nQuestion\n")
doc.active_channel.turns.append({
    "role": "assistant",
    "content": "Answer\n## /TOAS:CHANNEL",
    "marker": "## TOAS:ASSISTANT 16 tok",
})
rendered = render_transcript(doc, spaced=True)
assert "\\## /TOAS:CHANNEL" in rendered
parse_transcript_document(rendered)
```

The final parse reports an unclosed channel at the outer assistant marker.
Removing the explicit marker from this probe makes the reply adoptable
and preserves the literal closer in its content.

### Append, editor submission, and retry evidence

At `7a925c46`, the async editor entry point consumes submitted text before
the ordinary flat parser refuses the open sidebar. The baseline fails for
both inner USER and inner ASSISTANT frontiers. Neither gets to model
selection, permission checks, or generation. The selected disk transcript
and the default disk transcript remain byte-identical. Watch emits one
error and one terminal event, with zero output bytes. The async transport
appends `run` records for `started` and `failed` to the existing journal.
A fresh local preview creates an empty journal under the same refusal.
Distinguish this transport audit from message, model-call, and tool facts.

Replay the editor refusal from a temporary working directory with the
checkout's Python environment. The bound file has a plain USER frontier,
while the editor sends an open sidebar using CRLF.

```python
import json
import time
from pathlib import Path

from toas.daemon import handle_request

root = Path(".toas")
root.mkdir()
disk = root / "editor.md"
original = b"## TOAS:USER\r\nPlain disk question\r\n"
disk.write_bytes(original)
binding = {"surface_id": "editor", "transcript_path": str(disk)}
records = [
    {"kind": "surface_bind", "payload": binding},
    {"kind": "surface_select", "payload": {"surface_id": "editor"}},
]
journal = root / "events.jsonl"
prefix = b"".join((json.dumps(record) + "\n").encode() for record in records)
journal.write_bytes(prefix)

def request(op, **payload):
    response = handle_request({"request_id": op, "op": op, "payload": payload})
    assert response["ok"], response
    return response["payload"]

supplied = "## TOAS:CHANNEL sidebar\r\n### TOAS:USER\r\nEditor question\r\n"
run = request("step_async", session_text=supplied)["run_id"]
deadline = time.monotonic() + 5
while time.monotonic() < deadline:
    result = request("watch", run_id=run)
    if result["status"] == "failed":
        break
    time.sleep(0.02)
assert result["status"] == "failed" and result["next_offset"] == 0
assert "active transcript channel" in result["error"]
assert disk.read_bytes() == original
assert journal.read_bytes().startswith(prefix)
suffix = [json.loads(line) for line in journal.read_bytes()[len(prefix):].splitlines()]
assert sorted((r["kind"], r["payload"]["status"]) for r in suffix) == [
    ("run", "failed"), ("run", "started")
]
```

The writer replay used independent Python processes for each append with
`write_projected_channel_turns`. With main head `n1`, the initial side
USER `n2` attaches to `n1` and the generated ASSISTANT `n3` to `n2`.
Resubmitting the identical projection from observed `n3` adds zero bytes.
A winning follow-up adds `n4` under `n3`. A stale write still claiming
`n3` refuses with `channel head changed: fixture` and leaves the file
byte-identical. A fresh write observing `n4` can replace the authored
assistant by branching to `n5` under `n2`. A later follow-up observing
`n5` fails with `channel has multiple heads: fixture` even though the
authored edit uniquely matches it. The main head remains `n1` throughout.

A flat editor submission exercised the generation failure path as a
control. The provider fixture received the edited editor question rather
than the disk text. A rejected call appended a failure `llm_call` and no
message or tool facts. A fresh CLI retry against an edited CRLF file
selected with `--session` received only that file's USER turn. The new
assistant parent was the retry's USER and all earlier journal bytes
remained intact. A late stream callback after forced cancellation exposed
a flat-lane terminal-state inconsistency. Sidebar dispatch remains
unconnected to this lifecycle, so treat the flat result as a control.

| Additional state | Assertion for the scoped execution path | Baseline path or gap |
| --- | --- | --- |
| Same sidebar submitted through file, local stdin append, or a selected editor buffer | For equivalent authored documents, `plan.messages == expected_scoped_turns` and `append_parent == expected_authored_parent`. Editing only the selected buffer leaves both disk files byte-identical. | Flat parser refusal reaches the CLI before dispatch. Direct `step_async` confirms the editor buffer takes precedence and appends only activity audit on refusal. The local stdin input appends to the file transcript, while editor text replaces it. |
| Repeat the same matched side prefix, then use the adopted reply for a follow-up | `identical_append == []`, `new_user.parent == adopted_assistant.id`, and the durable main head stays constant. | The writer passes in the single-tip control. Dynamic occurrence and authored branch selection still need integration. |
| Two equal openings, one edited occurrence with a longer match, or a tie across different parents | `active_occurrence == authored_occurrence`. A unique longer match yields `parent == longest_authored_prefix_tip`. For a distinct-parent tie with no defined selection, `new_messages == [] and provider_calls == 0`. | The document parser distinguishes the occurrences. The writer requires an explicit ID and rejects multiple tips before comparing authored prefixes. |
| Another writer advances the observed tip before commit, or rollover removes it from the hot view | On refusal, `journal_after == journal_after_intervening_write` for durable message history and no assistant stdout. A fresh invocation recomputes occurrence, prefix, and source-qualified parent. | The locked writer rejects stale or unavailable selection with no new bytes. No current step spans inference and scoped append. |
| Provider rejects, retryable call exhausts attempts, or cancellation wins before commit | `new_assistant_messages == [] and new_tool_facts == [] and assistant_stdout == ""`. Previous bytes are a prefix of the final journal. Any permitted failure audit is distinct from authored message facts. Subsequent terminal observations agree. | Flat provider failure passes the append-only and no-assistant checks. The editor can report cancelled then failed when a late provider delta reaches the worker. Scoped lifecycle and audit are unexercised. |
| Commit wins before cancellation, or a fresh retry follows refusal, failure, or cancellation | An already committed assistant keeps its original parent and one durable occurrence. A fresh retry uses the new submitted document, with `assistant.parent == matched_authored_user.id`, and never adopts a prior unsubmitted reply. | Fresh flat retry passed with a changed session file and a clean authored parent. Scoped commit-before-cancel and the next step after an unadopted reply still require the route. |

The repeatable writer probe and five direct editor/control replays are in
`/private/tmp/toas-cycle-sidebar.VLvRCe/writer-replay.{py,log}` and
`/private/tmp/toas-cycle-sidebar.VLvRCe/rpc-replay.{py,log}`. The probes
use the real handler and a deterministic stand-in at the provider boundary.
The direct handler exercises the submitted payload without opening a daemon
socket. No local code or test changes were needed for this pass.

Before editing, have the operator confirm the pre-edit assertions,
including how distinct-parent ties and sealed-only candidates should
refuse, and whether activity-only audit may create a journal on async
refusal. Keep successful scoped output gated on the locked append result.

The PM independently replayed the inline editor fixture, the writer probe,
and the extended editor and retry control. Fresh local CRLF file and stdin
runs emitted no assistant output and preserved the disk transcript. With
no history, step left an empty journal. After seeding normal main history
with a /pwd step, the same sidebar refusal preserved every journal byte.
The isolated full check passed on the same runtime tree with 4,383 tests,
nine skips, 100% coverage, 17 acceptance scenarios, Ruff, and mypy.
Evidence is in `/private/tmp/toas-cycle-sidebar.VLvRCe/` under
`pm-replay.log`, `pm-rpc-final.log`, `pm-writer-final.log`, and
`check-final.log`.

The flat cancellation control used a provider stand-in against the direct
editor handler. Watch first returned `cancelled` with one `run_done`,
then returned `failed` after the late callback. The journal retained
its prefix and added a failed model-call audit with no assistant message
or tool facts. The
[Gemini REST cancellation task](../closed/261206-gemini-rest-cancellation-changes-to-failure.md)
records the verified ordinary-chat fix. The real stdio host reproduced the
original defect using a gated Gemini REST stream at `36cb13c7`. Scoped
cancellation and retry still need verification once sidebar execution is
available.

## Open-channel `toas step` vertical slice — 2026-12-15

Landed the first end-to-end open-channel stepping slice (`src/toas/runtime/channel_step.py`,
`src/toas/operator_api.py`, `src/toas/runtime/step_context_runtime.py`,
`src/toas/cli_session_commands.py`, `tests/test_channel_step.py`):

- **Shared projection (`build_channel_projection`)**: `toas llm-input` and
  `toas step` / `toas step --preview` now share one projection path for
  `sidebar`, `help`, and `meta` channels, resolving model/endpoint settings
  from the active main lineage while keeping main-thread native tools out of
  channel requests.
- **Turn cadence & durable side-branch persistence**:
  - `### TOAS:USER` (or unadorned preamble) runs inference through
    `GenerationRunner.generate_state_packet`, normalizes the inner marker to
    `### TOAS:ASSISTANT` (preserving turn telemetry stamps), persists unmatched
    side turns + `llm_call` audit under `journal_write_lock` with explicit
    parentage (`n0` for fresh channels or longest matched side-prefix tip on
    continuation/edit branching), and emits via the normal projection/streaming
    callbacks.
  - Assistant-tail or empty open channels persist any unmatched authored edit
    and emit a blank `### TOAS:USER` prompt without calling the model.
  - Closing the channel (`## /TOAS:CHANNEL`) resumes the main thread without
    leaking side turns into main `llm-input` or main `list_heads`.
- **Refusal defaults (decided (cycle))**: distinct-parent lineage ties, kind
  mismatches, `continue=` attributes, and `--infer-from` refuse before
  inference and append zero journal records.
- **Verification**: Full `./scripts/check.sh` passed (4,917 passed, 9 skipped,
  100.00% coverage across 193 files, 17 acceptance scenarios, Ruff, Mypy,
  workboard invariants, and design-metric ratchet with 5 lowered ceilings).
  Live CLI smoke confirmed `toas llm-input`, `toas step --preview`, and empty
  `toas step` on `meta` and `help` channels.
- **Vim plugin projection fix**: Updated `vim/plugin/toas.vim` turn-marker
  regexes (`^## TOAS:` -> `^#\{2,3\} TOAS:`) so `### TOAS:ASSISTANT` and
  `### TOAS:USER` channel projections are recognized directly instead of being
  prefixed with an outer `## TOAS:ASSISTANT` header (`channel_projection_lane`
  in `tests/test_vim_plugin_local_host_projection_cases.py`).

## Reconciliation & edge closure — 2026-12-15

Closed remaining edge gaps on top of `8b475f4c`:

- **Async `### TOAS:ASSISTANT` suppression parity (`src/toas/runtime/async_step_runtime_worker.py`)**:
  `_is_rendered_assistant_projection` now matches both `## TOAS:ASSISTANT` and
  `### TOAS:ASSISTANT` (with marker boundary check via regex),
  fixing duplicate `projection_delta` emission on `reasoning_fallback` in `step_async`
  open-channel runs. Verified end-to-end via `handle_request` (`step_async` + `watch`)
  covering `session_text` disk override, normal inference, assistant-tail/empty
  `### TOAS:USER` emission, and `reasoning_fallback` suppression.
- **Sealed named channel refusal (`src/toas/runtime/channel_step.py`)**:
  `resolve_channel_append_parent` now checks `read_logical_history(str(events_path))`
  when `not heads` and the channel uses an explicit `id=<name>`, raising
  `ValueError("channel is sealed and cannot continue without rollover contract: <id>")`
  before inference and without mutating hot or segment files. Unnamed
  `inline:<idx>:<kind>` channels remain unblocked after sealing.
- **Profile parity, escaping, and model-selector isolation (`tests/test_channel_step.py`)**:
  Verified `help` profile parity (`help-reference_v1` + zero main turns), `meta`
  profile main-edit reactivity (updated `<transcript>` subject without re-appending
  prior side turns), literal `## /TOAS:CHANNEL` escaping on stdout/transcript with
  unescaped journal storage and open reparse, and verbatim `/model select fixture-missing`
  isolation through real `GenerationRunner` / `resolve_model_invocation` (both fenced
  and bare).
- **Closure status**: All In Scope items and Acceptance Criteria 1–3 are satisfied.
  Explicitly out-of-scope follow-ons (`continue=` composition, channel-native tool
  calling, rich `help` / `meta` presets) and optional future cross-segment side-channel
  rollover carryover / dedicated scoped mid-stream cancel probes remain non-blocking
  follow-on work under `261205-inline-transcript-subchannels`.

## Release Note

Added open-channel `toas step` and `toas step --async` routing for `## TOAS:CHANNEL` frontiers (`sidebar`, `help`, and `meta`), isolating channel turns onto channel-scoped graph lineages, preserving `### TOAS:ASSISTANT` projections across Vim and async streaming, and refusing sealed explicit channel IDs before inference.
