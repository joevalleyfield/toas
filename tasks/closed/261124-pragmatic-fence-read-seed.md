# Pragmatic Fence Read Seed

Filed as: 261124-pragmatic-fence-read-seed
FKA:
AKA:
Legacy index:

keywords: prompts, bootstrap, read_file, action channels

Teach Bash, Python, and PowerShell execution fences in an opt-in pragmatic seed.

## Progress

`session-start/templates/pragmatic-fence-read_v1` demonstrates bounded script
reads with literal executable fences. Structured tools still use the YAML
action lane, including `read_file` when file and line annotations are needed.
The seed reuses the runtime's existing script lanes and can be selected with
`session.bootstrap_prompt_ref`.

## Follow-on

Evaluate script-read provenance at the tool result boundary. Start with a
literal workspace path and a line-preserving read such as `head -n N`,
`sed -n 'M,Np'`, or `Get-Content -LiteralPath … -TotalCount N`. Preserve the
script request and annotate its successful stdout only when the source and range
are unambiguous. Check filters and transformations such as `awk` and `cut`
separately before treating their output as importable source. Dynamic paths,
multiple sources, and ambiguous streams should keep their ordinary projection.

The live retry exposed two issues. The seed advertised YAML shell operations
alongside script fences, and its rendered schema could be staged as a call
after `/prompt`. The revised seed keeps script tools out of its YAML inventory,
quotes executable specimens for teaching, and demonstrates `pwd && ls -la`
inside the Bash fence. The live failure was an unknown-tool result on the
schema placeholder followed by a model-authored YAML shell call.

## Closure

Verified the revised seed through `/prompt` and 137 focused prompt and runtime
tests. In the live retry, Qwen emitted the initial `ls` as a Bash fence and
proceeded to read `AGENTS.md`.
