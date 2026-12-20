Filed as: 261220-cli-user-shell-live-output-adoption
FKA:
AKA: redirected step stdout purity; restoration read live progress
Legacy index:

keywords: surface, implementation, active, correctness, shell, streaming, transcript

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
