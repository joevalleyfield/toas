# Consider State Result History Side-Slip

Filed as: 261010-state-result-history-sideslip
FKA:
AKA: state result import branch; duplicated state after projected results
Legacy index:

keywords: runtime, implementation, active, correctness, provenance, state, history, projection

Related: `260926-state-step-requirements`; `261002-state-transcript-branching-and-modification`

Status: CLOSED 2026-12-11. First inference preserves adopted RESULT lineage.

## Operator decision (2026-12-11)

Resolve apparent contradictions by applying TOAS's hierarchy of principles
before escalating a design choice. The submitted transcript governs the
current step. The append-only journal is canonical for what already happened.
Reconciliation reuses the matching prefix and branches at the first change.
Projection, packet construction, and current implementation shortcuts must
serve those guarantees. Infer the outcome from the established architecture
when it resolves the question. Bring the operator choices that the
architecture leaves genuinely open.

When the operator submits RESULT-bearing USER turns and state inference uses
them, reconcile and persist those turns on that first inference, including
verbatim adoption. Parent the inferred successor after the submitted turns it
used, in transcript order. Keep the previous state as the predecessor in the
state transition. The original tool requests and results remain execution
facts. The adopted USER turns carry the operator's choice of observation, even
when that choice is to copy the output verbatim. The state packet's observation
window governs model visibility and has no effect on durable message lineage.

Start with inference parent selection in
`src/toas/cli_session_commands.py` and the state-prefix cutoff in
`src/toas/runtime/state_step.py`. The ID used when recording inference and the
message written for its successor must agree. Preserve prior journal records,
including lineages written before this fix.

## Acceptance checks

Use the standalone CLI reproduction below with a deterministic local
provider. Check emitted stdout, captured model inputs, and the journal after
each fresh invocation.

- **Before adoption.** Execute the two authored shell commands. Confirm two
  request/result pairs and two projected USER RESULT turns. The projected
  turns enter message lineage only once submitted and stepped.
- **Verbatim adoption.** Submit the two projected turns and step. The request
  includes both bodies in order. The journal already contains both USER
  turns in order under the command turn and one `STATE/2` under the last
  RESULT turn. The accepted transition and snapshot refer to that same
  successor ID, with `STATE/1` as the transition's prior state.
- **Unchanged continuation and retry.** A fresh retry of the same inference
  input with the same model response reuses all message IDs. Adopt the
  returned `STATE/2` verbatim and step again. The new `STATE/3` descends from
  that same `STATE/2`; neither the RESULT messages nor `STATE/2` gain a
  second copy. The retry may record another inference attempt.
- **Edited adoption.** Change the first RESULT body at the original inference
  frontier. The request includes the edited body and unchanged second body.
  The journal forks at the first edited turn from the same matching command
  prefix. The new `STATE/2` has a distinct ID even if the stub returns the
  same state text. Continue from the edited branch in a fresh process and
  verify it retains its own `STATE/2` ID.
- **Preservation.** Every step preserves the authored transcript and exact
  prior journal bytes. Inference, retry, and successor adoption add no shell
  request or result records. Verify a pre-fix journal remains readable and
  can advance from its submitted transcript with its historical records
  intact.

Update the reproduction's expected post-fix outcome and run
`./scripts/check.sh` before closure.

## Evidence

Dogfood `.toas/session-20261010-1247-preview-request-pretty-inspection.md`
and `.toas/events.jsonl`, inspected 2026-10-10:

- Event-log line 478: `n95` is the user turn containing two shell commands,
  `cat AGENTS.md` and `cat tasks/open/261010-preview-request-pretty-inspection.md`.
- Line 490: generated `STATE/2` message `n96` follows `n95`.
- Lines 493-495: projected RESULT blocks become durable user messages `n97`
  (parent `n95`) and `n98` (parent `n97`); state `n99` follows `n98`.
- `n96` and `n99` have identical content and metadata. Ordinary stepping has
  produced a second lineage containing the imported result turns.
- Adjacent audit mismatch: line 479 records only the second `cat` in the
  `tool_request`, while lines 480-481 record both tool results.

Line numbers describe the inspected append-only file; message IDs and content
are the durable evidence handles.

## Direct user-shell audit replay (2026-12-03)

The historical one-request/two-result mismatch did not reproduce at
`962fa498`. Six isolated CLI fixtures exercised the direct user `$` path
with RPC off and no model calls:

| Frontier | Journal pairs in execution order |
| --- | --- |
| Ordinary single command | `printf audit-first` (0) |
| Ordinary and state-seeded two-command turn | `printf audit-first` (0), `printf audit-second` (0) |
| Ordinary and state-seeded shell-only failure | `false` (1), `printf audit-second` (0) |
| Ordinary mixed turn | `printf audit-first` (0), `/shell list`, `false` (1) |

Every attempted shell command had its own adjacent `tool_request` and
`tool_result` tied to the authored user message, with matching argv,
exit status, and output. The mixed turn staged an editable retry
containing `false` and the remaining command, whose marker appeared only
in retry source. The remaining command had no request, result, or live
output. The shell-only sequence still ran its second command after the
first failed.

For each fixture, the first step left the transcript byte-identical.
Read-only `history 10` and `transcript` left the journal byte-identical.
After verbatim adoption of the initial stdout, a separate `/shell list`
in a fresh process retained the exact journal prefix and appended only
the new operator command request/result among non-message records. The
compact history view displayed the first line of the user turn. The raw
journal retained both authored lines and the complete audit pairs.

Source review places the current behavior in the ordered intent writer
introduced in `96bc4bc1`. The runtime attaches the actual candidate to
each result of a multi-intent turn, and the writer uses those candidates
instead of re-extracting a single tail-shell request.

Keep the direct shell audit question historical. The original state
lineage and observation-projection question remains open here. This replay
used state seeds without model generation and did not exercise transport
parity. Probe and captured stdout, transcript, and journal snapshots:
`/private/tmp/toas-audit-cycle.OgvhTC/probe.py` and
`/private/tmp/toas-audit-cycle.OgvhTC/replay-_magwwgi/`.

## Fix verification (2026-12-11)

Accepted inference writes the unmatched authored suffix and generated
successor as one message batch from the matching prefix. The transition
and snapshot use the ID returned by that write. Observation selection and
the successor's previous-state reference keep their original scope.

Fresh RPC-off CLI steps against a deterministic OpenAI-compatible localhost
provider exercised both RESULT turns, an identical retry, an edit to the
first body, and continuation on both branches. The provider received the
submitted observations in order. Each branch continued from its own
STATE/2 ID even though both STATE/2 bodies were identical. The original
tool execution stayed at two request/result pairs. Prior journal and
authored session bytes were preserved at every step.

A captured pre-fix journal advanced from the submitted transcript in two
fresh invocations. Its older STATE/2 and execution facts remained intact
and the retry reused every message. Injecting a failure after message
persistence and before the transition append also reused the same IDs
when retried in a fresh process. An elided transcript with an explicit
state anchor linked its observation under that anchor and reused the
same successor on retry.

Full check passed 4,821 tests with nine skips, 100% statement coverage,
17 acceptance scenarios, Ruff, and mypy.
Fresh CLI captures and the full check log are in
`/private/tmp/toas-state-cycle-evidence-01a26532/`.

## Successor adoption replay (2026-12-11)

Reproduced at `d39dcc5b` in fresh RPC-off CLI processes with a synthetic
loopback provider. Stepping the two authored shell commands generated two
result fragments and two request/result pairs. After adopting the fragments,
the first inference produced `STATE/2` as a child of the original command
turn. It used both result bodies in the request and did not append any RESULT
messages. Resubmitting this exact inference input made another model call
and recorded another transition on the same content-addressed state node.

The extra branch appears **after appending the resulting STATE/2 and stepping
again**. Reconciliation appends the two adopted result-only USER turns, then
the same STATE/2 body under their new parent, then STATE/3. The prior STATE/2
and its transition remain on the other branch. No shell commands rerun.
When the operator edits the first body before inferring STATE/2, the request
uses the edited body and retains the second body and authored command text.
A responder that returns a different patch for that edit produces a
distinct STATE/2. Adopting that STATE/2 also materializes its two historical
USER result turns and the state under them. Repeating the fully materialized
submission adds an inference transition without duplicating its message
lineage. Each step preserved the authored file and existing journal bytes.

### Reproduce

Run in a disposable directory with the checkout's `toas` on PATH. The
provider emits a fixed state patch so state contents can be compared exactly.

```sh
python3 - <<'PYTHON'
import json
import os
from pathlib import Path
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

requests = []

class Stub(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(json.loads(body["messages"][0]["content"]))
        answer = json.dumps({"state_patch": {"status": "checked"}, "tool_calls": []})
        body = json.dumps({"id": "probe", "object": "chat.completion", "model": "stub",
                           "choices": [{"index": 0, "finish_reason": "stop",
                                        "message": {"role": "assistant", "content": answer}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

with ThreadingHTTPServer(("127.0.0.1", 0), Stub) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    Path(".toas").mkdir()
    Path(".toas/config.toml").write_text(
        f'[llm]\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\n'
        'model = "stub"\n[generation]\nmax_retries = 0\n'
        '[runtime]\nstreaming_mode = "disabled"\n'
    )
    home = Path(".toas/probe-home").resolve()
    home.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               TOAS_RPC_MODE="off", TOAS_LLM_STREAM_MODE="off",
               TOAS_LLM_API_KEY="stub", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
               TOAS_LLM_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")

    def step(body):
        prior = journal.read_bytes() if journal.exists() else b""
        session.write_bytes(body)
        output = subprocess.check_output(["toas", "step"], env=env)
        assert session.read_bytes() == body and journal.read_bytes().startswith(prior)
        return output

    def rows():
        return [json.loads(line) for line in journal.read_bytes().splitlines()]

    def messages():
        return {row["id"]: row for row in rows() if "role" in row}

    def infer(body, first_text):
        result = step(body)
        assert b"## TOAS:STATE/2" in result
        observations = requests[-1]["observation"]["tool_outcomes"]
        assert first_text in str(observations[0]) and "audit-second" in str(observations[1])
        records = rows()
        transition = [r for r in records if r.get("source") == "model"][-1]
        snapshot = next(r for r in records if r.get("kind") == "state_snapshot"
                        and r["transition_id"] == transition["transition_id"])
        lineage = messages()
        successor = lineage[transition["message_id"]]
        second = lineage[successor["parent"]]
        first = lineage[second["parent"]]
        assert first["parent"] == command_id and first["role"] == second["role"] == "user"
        assert first_text in first["content"] and "audit-second" in second["content"]
        assert snapshot["message_id"] == successor["id"]
        assert transition["state_before"] == {"goal": "verify"}
        assert "ref: STATE/1" in successor["content"]
        return result, successor

    text = (b"## TOAS:STATE/1\n\nstate: {goal: verify}\npending_tools: []\n"
            b"\n## TOAS:USER\n\n$ printf audit-first\n$ printf audit-second\n")
    projected = step(text)
    assert not requests
    _, command_id = messages()
    results = b"## TOAS:USER" + projected.split(b"## TOAS:USER", 1)[1]
    with_results = text + b"\n" + results
    rendered, successor = infer(with_results, "audit-first")
    initial_messages = messages()
    assert infer(with_results, "audit-first") == (rendered, successor)
    assert messages() == initial_messages

    edited = with_results.replace(b"\naudit-first\n", b"\ncorrected-first\n")
    edited_rendered, edited_successor = infer(edited, "corrected-first")
    assert edited_successor["content"] == successor["content"]
    assert edited_successor["id"] != successor["id"]
    for body, output, state in ((with_results, rendered, successor), (edited, edited_rendered, edited_successor)):
        before = set(messages())
        assert b"## TOAS:STATE/3" in step(body + b"\n" + output)
        after = messages()
        (next_id,) = after.keys() - before
        assert after[next_id]["parent"] == state["id"]
        print(state["id"], "->", next_id)
    assert sum(row.get("kind") == "tool_request" for row in rows()) == 2
    assert sum(row.get("kind") == "tool_result" for row in rows()) == 2
    server.shutdown()
PYTHON
```

Extended synthetic replay and captures:
`/private/tmp/toas-cycle-01a26421.5OkYGHRD/sideslip-clean/`.

The full check on the same runtime passed 4,536 tests, nine skips, 100%
statement coverage, 17 acceptance scenarios, Ruff, and mypy.
Log: `/private/tmp/toas-cycle-01a26421.5OkYGHRD/full-check-final.log`.
