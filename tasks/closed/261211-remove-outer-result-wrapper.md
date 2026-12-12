Filed as: 261211-remove-outer-result-wrapper
FKA:
AKA: redundant inert wrapper; nested Markdown tool output
Legacy index:

keywords: runtime, projection, historical, correctness, transcript, tools

# Remove the outer result wrapper

Status: CLOSED — producer fences preserve RESULT adoption and following turns

The transcript renderer scanned already-rendered tool output for command-like
lines. A command example inside a fenced Markdown file could trigger a second
fence and hide subsequent turn markers.

The transcript renderer now passes through the producer's fence. Workspace
commands fence returned paths, and the default tool renderer fences a
separate result body, including one-line output after a summary. Prompt
browse results still offer command lines for operator use.

## Fresh CLI verification

In a temporary workspace, put the following in `sample.md`:

````markdown
## Sample

```bash
/config show
$ printf echoed
```
````

Submit a USER turn ending in `$ cat sample.md` with
`TOAS_RPC_MODE=off toas step`. Append the projected USER RESULT turn,
starting at its role marker, then add a distinct USER turn ending in
`$ printf adopted` and run a fresh step. The old projection added a
second wrapper, and the journal absorbed the following USER turn into
the RESULT. The fixed projection emitted a single sized `toas-output`
fence for the file and recorded the next command in a separate USER turn.

Adopting a bare `/pwd` result from the draft caused an unknown-command
result instead of continuing normally. Adopting a one-line `echo_block`
result could dispatch its echoed text. Fresh steps and request previews
verified the corrected producer fences for a workspace path, echoed
`$ printf echoed`, and echoed `/config show`. Result-only adoption
reached inference. A subsequent authored command generated exactly one
tool request and result. The authored transcript and prior journal
prefix stayed byte-identical during each step.
