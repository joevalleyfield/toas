Filed as: 261220-cli-user-shell-live-output-adoption
FKA:
AKA: redirected step stdout purity; restoration read live progress
Legacy index:

keywords: surface, implementation, historical, correctness, shell, streaming, transcript

Related: `261219-practitioner-narrative-guides`

# Keep CLI live shell progress out of adopted stdout

## Intent

An operator capturing a successor's restoration read with `toas step >
restore.md` should be able to adopt all of the stdout as a transcript
consequence. This also matters for editor insertion and automated stepping.

## Reproduction (verified 2026-12-20)

Baseline `7fb8bdff`. From a disposable workspace set the user frontier
to `$ cat rates.txt` with a file containing `rate = 1.2`. Run
`TOAS_RPC_MODE=off toas step > restore.md`. The captured stdout begins
with raw `rate = 1.2` before the rendered `## TOAS:USER` / RESULT containing
the same value. Appending the whole stdout duplicates the value in the
request preview; a raw role-marker line could also alter transcript parsing.
`TOAS_STREAM_STDOUT=0` does not change the user lane's intentional streaming
override.

## Acceptance

- Local synchronous CLI and sync RPC/fallback stdout contain only newly
  rendered consequences when captured, including for raw marker-like output.
- Interactive terminal and typed async/persistent streams preserve progress
  behavior. Keep shell authority, subprocess streams, and durable result
  records intact.
- Guide can adopt the complete captured output without substring selection.
- Verify the ordinary CLI command and the next model-request preview in a
  fresh process, and run the full gate.

## Resolution (verified 2026-12-20)

The synchronous CLI adapter now uses the existing tool-stream emitter to
suppress live progress when stdout is captured. The terminal case
retains the raw stdout stream; existing typed emitters keep their event
delivery. The sync RPC handler also returns a clean stdout consequence.
No lane override, subprocess capture, authority, or journal record changed.

Fresh checkout CLI continuation from the recorded handoff read a file with
the adversarial two-line content `## TOAS:USER` and `rate = 1.2`. Stdout
began with the rendered user/result turn and escaped the marker in the
inert file block. Appending the complete
stdout and previewing the next request yielded three messages (bootstrap,
handoff, user), exactly one value inside the result, and preserved the raw
marker as file content. The durable tool result preserved the marker and
value in its normal newline-trimmed stdout representation. The original
journal prefix and predecessor transcript remained byte-identical. A headless Vim `:r !toas step --session ...`
with default `shellredir=>%s 2>&1` inserted the same single RESULT and the
next fresh-process preview retained the marker as inert file text. Direct
CLI and sync RPC regression tests cover captured, terminal, and existing
typed emitter cases. Xtrace coverage verifies both terminal progress and
captured combined output. Full check passed: 5,454 tests, nine skipped,
100% statement coverage, all 17 acceptance scenarios, timing, Ruff, mypy,
workboard invariants, and design-metric ratchet.

## Release Note

Captured synchronous CLI steps suppress live shell progress so stdout
contains adoptable transcript consequences. Interactive terminal and typed
streaming retain live progress.
