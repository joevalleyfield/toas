# Consider State Result History Side-Slip

Filed as: 261010-state-result-history-sideslip
FKA:
AKA: state result import branch; duplicated state after projected results
Legacy index:

keywords: runtime, investigation, blocked, provenance, state, history, projection

Related: `260926-state-step-requirements`; `261002-state-transcript-branching-and-modification`

Status: OPEN; reproduced, awaiting an identity and lineage decision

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

## Disposition

The operator considers the side-slip a likely known state-mode issue/quirk,
with lower priority than inference resilience. This task preserves evidence
for future review; it does not declare a new repair urgent or assume existing
state-mode reconciliation should be redesigned. Keep the adjacent request/result
audit mismatch distinct if it eventually receives its own investigation.

## Future Questions

- Is result re-import and state re-materialization intentional compatibility
  behavior, or should projected results reconcile without becoming user events?
- What should state identity and provenance mean across an unchanged projected
  transcript, and which existing tasks already own that contract?
- Does multi-command user-shell audit capture need an independent follow-on?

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

class Stub(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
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

    text = (b"## TOAS:STATE/1\n\nstate: {goal: verify}\npending_tools: []\n"
            b"\n## TOAS:USER\n\n$ printf audit-first\n$ printf audit-second\n")
    projected = step(text)
    results = b"## TOAS:USER" + projected.split(b"## TOAS:USER", 1)[1]
    with_results = text + b"\n" + results
    successor = step(with_results)
    assert b"## TOAS:STATE/2" in successor
    assert b"## TOAS:STATE/3" in step(with_results + b"\n" + successor)
    server.shutdown()

rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
states = [r for r in rows if r.get("role") == "state" and
          r["content"].splitlines()[0] == "protocol:" and
          "ref: STATE/1" in r["content"]]
assert len(states) == 2 and states[0]["content"] == states[1]["content"]
assert states[0]["parent"] != states[1]["parent"]
assert sum(r.get("role") == "user" and r["content"].startswith("### RESULT")
           for r in rows) == 2
assert sum(r.get("kind") == "tool_request" for r in rows) == 2
print([(r["id"], r["parent"]) for r in states])
PYTHON
```

### Operator decision

The state runtime currently uses the observation suffix in the inference
packet while its message reconciliation materializes only the prefix
through the active state. Once a newer state is submitted, that prefix
includes the previously observed RESULT turns. Start with inference parent
selection in `cli_session_commands.py` and the state prefix cut in
`runtime/state_step.py`. Decide whether exact adopted
results should participate in message lineage at the time of inference, or
whether reconciliation should preserve the inferred state's original identity
across unchanged result adoption and retain the observations in operational
records. In the latter case, define when an edited or manually authored
RESULT becomes a lineage turn and how to prove an exact match for legacy
projections. Both policies must preserve the submitted text's authority,
keep edited observations visible, and preserve prior journal bytes.
The next implementation should exercise the inference and following
successor adoption together, compare verbatim and edited cases, and preserve
the two original shell audit pairs without rerunning those commands.

Extended synthetic replay and captures:
`/private/tmp/toas-cycle-01a26421.5OkYGHRD/sideslip-clean/`.

The full check on the same runtime passed 4,536 tests, nine skips, 100%
statement coverage, 17 acceptance scenarios, Ruff, and mypy.
Log: `/private/tmp/toas-cycle-01a26421.5OkYGHRD/full-check-final.log`.
