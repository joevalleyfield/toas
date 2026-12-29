Filed as: 261229-distinguish-unselected-native-calls-from-failures
FKA:
AKA: distinguish unselected native calls from failures
Legacy index:

keywords: historical, runtime, implementation, correctness, native, projection

Related: `261228-named-turn-run-stage-and-view-cycling`; `261227-native-result-attribution`

# Distinguish unselected native calls from failures

## Intent

Tell the model which calls the operator omitted from a selected run and which were skipped after a failure. Keep the provider call IDs and the first observation attached to each attempted slot.

## Verified on 5939342e

The next model request reports a failure that never occurred. An operator
selecting only a read from a native batch can lead the model to diagnose
an earlier command that the operator deliberately omitted.

In a disposable workspace use `TOAS_RPC_MODE=off` and a local OpenAI-compatible
endpoint with `capability_advertisement.lane = "native"`, native tools
`echo` and `read_file`, and `session.telemetry_decorations = "compact"`.
Create `note.txt` containing `old-observation`. Start with one user turn
asking to inspect it. Run `toas step` and adopt the assistant response with
two native calls in order, `c0` echo(text="skip") and `c1` read_file(path="note.txt").
Append this turn before executing the batch.

```markdown
## TOAS:CONTROL

/run bravo.p1.o2 --bounded
```

Run `toas step`, adopt the successful read, then append a user question
and step again. The journal records one successful run with selector
`bravo.p1.o2`. The next request contains the correct read under `c1` but
reports `Not executed (stopped at earlier failure).` under `c0`. The same
case is covered by `uv run pytest tests/test_cli_session_commands.py -k
test_project_native_tool_results_transcript_authoritative_recovery_and_fakes
--no-cov`, which currently expects the shared failure placeholder.

## Delivered

The [native projection](../../src/toas/runtime/native_tool_results.py) uses
the same named source IDs as execution. Unqualified runs use step-local
numbering, including an initial grant. Only an observed failure at the end
of the first attempt accounts for a stopped selected tail. The provider
receives a distinct explanation for calls outside the selection and for
missing observations. The transcript supplies the results, including edits.
Untagged results retain positional interpretation.

## Verification

On 95da9906, extend the reproduction with `c2` echo(text="end"). Using
mixed view, run `/run bravo.p2.. --bounded`. Both the read and echo succeeded,
but the next request reported c2 stopped and put its result in user text.
Removing the first selected result before adoption also moved the echo to
c1. A combined `/shell add uname` and `/run p1.o2.. --bounded` lost the
native envelope entirely when the acknowledgment preceded the results.

Fresh CLI processes against loopback Chat Completions now retain c0, c1
and c2 in order. Selecting the read alone marks both echoes unselected.
Selecting the tail puts the successful echo under c2, even when the first
result was removed. An absent file leaves the original error under c1 and
only c2 stopped. A later named read of the changed file appears once in
ordinary user text. Verified JSON, mixed, materialized YAML, compact and
comment stamps, session and workspace grants, unchanged submitted bytes
and append-only journal prefixes. The native projection tests cover
conflicting tags and hand-authored results alongside provider round trips.

## Release Note

Native tool results distinguish omitted calls, missing observations and
work stopped by a failure. Selecting a tail across several plans keeps each
observed result with its original call ID.
