Filed as: 261211-joined-output-fence-opener
FKA:
AKA: investigate joined output fence opener
Legacy index:

keywords: active, investigation, runtime, transcript, projection

# Investigate joined output fence opener

Find where the newline between a stream label and its output fence
disappears before transcript adoption. A closed output block must leave
later turn headings visible to the parser on the next step.

## Incident and smallest reproduction

Journal line 1042 contains an adopted USER message with
````stdout: ```text toas-output```` on one line. The bare closer then acts
as an opener and absorbs the subsequent assistant heading. Re-rendering
the recorded Python result at journal line 1039 yields the label and the
opener on separate lines. The current working file
`.toas/session-261211-1854-close-model-effort-configuration.md` also shows
separate lines 1901 and 1902. The historical adopted message establishes
the malformed bytes. The original projection and immediate buffer state
are unavailable.

From an empty scratch directory, create the following transcript and
run both previews.

````bash
cat > separate.md <<'EOF_TRANSCRIPT'
## TOAS:USER

### RESULT

stdout:
```text toas-output kind=stdout source=tool.python_script potency=inert
probe
```

## TOAS:ASSISTANT

Reply
EOF_TRANSCRIPT
python3 - <<'PY'
from pathlib import Path
good = Path("separate.md").read_text()
Path("joined.md").write_text(good.replace("stdout:\n", "stdout: ", 1))
PY
TOAS_RPC_MODE=off toas step --session separate.md --preview-request
TOAS_RPC_MODE=off toas step --session joined.md --preview-request
````

The separate transcript has an assistant frontier and reports
`frontier_did_not_reach_model_inference`. The joined transcript reaches
`phase: infer` and displays one USER message containing the literal
assistant heading and reply. No model call is needed to reproduce this
difference. An independent replay with a real Python fence and its
fresh CLI result showed the same two outcomes with prior journal bytes
unchanged.

## Projection and editor replay

On committed baseline `646527f7` and operator snapshot `f24aa259`, run
a fresh `toas step` from this authored input.

````markdown
## TOAS:USER

```python exec
import sys
print("stdout-joined-probe")
print("stderr-joined-probe", file=sys.stderr)
```
````

Both local CLI runs emitted `stdout:\n` followed by the fence opener.
In a separate directory, open the authored input in Vim, put the cursor
on its last line, run `:ToasStep` with default nonblocking stdio host,
and wait for success. Append an assistant turn containing
`assistant-turn-probe` and then a user turn containing
`$ printf adoption-probe`. Step again from the last line.

A byte-capturing stdio proxy showed a raw tool progress event and a
separate `projection_delta` containing the complete RESULT, including
the label and opener in the same decoded event. The current plugin
kept the newline in the finalized buffer and in the file it saved
before the next `step_async`. The saved file parsed the assistant
heading as a turn. The next step recorded the separate assistant
message, dispatched only the new command, and left two tool
request/result pairs and zero model calls across the two steps.
The baseline and wrapper-removal snapshot both passed. On the snapshot,
adding a 250 ms pause before printing and printing an additional 160
lines (triggering spill) also preserved the assistant boundary. The
spill inserted a limits line between the standalone label and opener.

## Next action

The investigation stays open pending a capture of the original failure.
The first confirmed malformed stage is the historical adopted message.
On recurrence, capture the original
wire projection and buffer immediately after finalization and
immediately before submission. Compare those bytes with the first
adopted message to locate the failing stage. Keep the test for a
verified producer fix at the public step and adoption seam.
