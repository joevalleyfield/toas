Filed as: 261224-preserve-bounded-run-recovery
FKA:
AKA: bounded retry; /run --bounded recovery
Legacy index:

Parent: `260831-transcript-source-reference-operations`
Related: `261223-disallow-frontier-run-and-flipview-ergonomics`

keywords: active, runtime, implementation, correctness, recovery, authority

# Preserve bounded /run recovery

## Intent

An operator who corrects a failed operation must retain their chosen shell
authority for all remaining references, including after a second failure.

## Reproduction

At 07193d1e, in an isolated workspace, step this transcript.

```text
## TOAS:ASSISTANT

```yaml
- tool_name: read_file
  args: {path: missing.txt}
- tool_name: shell_script
  args: {script: "echo tail > marker", cwd: ".."}
```

## TOAS:USER

/run p1 --bounded
```

Create found.txt, append the output with missing.txt replaced by found.txt
and step again. The generated suffix says bounded but emits plain /run p1.o2,
which writes the marker outside the workspace. Direct /run p1.o2 --bounded
rejects the same cwd.

## Acceptance

Verify fresh steps with the generated retry, including repeated failures,
allowed and rejected working directories, and ordinary user authority.
Keep the transcript and journal prefix intact. Make the recovery text,
help and capabilities match the executable commands.
