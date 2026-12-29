Filed as: 261229-distinguish-unselected-native-calls-from-failures
FKA:
AKA: distinguish unselected native calls from failures
Legacy index:

keywords: active, runtime, implementation, correctness, native, projection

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

## Next engineering action

Use the selected range in [native_tool_results.py](../../src/toas/runtime/native_tool_results.py)
to distinguish omitted slots from a selected suffix stopped by an observed
failure. For missing results without evidence of a cause, report only what
the transcript establishes. Update the existing projection test and check
the next request after selecting a middle operation, after a real failure,
and after refreshing the read. Preserve the original call IDs and result
order, keep the refreshed observation in ordinary user text, and ensure
the journal prefix stays intact.
