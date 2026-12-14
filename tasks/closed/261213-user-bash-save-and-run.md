Filed as: 261213-user-bash-save-and-run
FKA:
AKA: run the staged file in user bash save-and-run
Legacy index:

keywords: historical, bugfix, runtime, implementation, correctness, fences

Parent: `261213-unify-fence-verbs-and-prompt`

# Run the staged file in USER Bash save-and-run

## Intent

Execute the saved Bash script through the USER fence lane after a successful write.

## Reproduction

Verified at `1478fb1c` using a fresh CLI process on macOS. In an empty
workspace, create `.toas/session.md` with this transcript and run
`TOAS_RPC_MODE=off toas step` from the workspace root.

````markdown
## TOAS:USER

```bash write path=example.sh exec
printf 'hello\n'
```
````

The write RESULT reports 17 bytes and the file remains with the authored
body. The run RESULT reports `script must be a non-empty string`. The
journal request contains a `write_file` operation and a `shell_script`
operation with `args.path = "example.sh"`. The journal records one
successful write and one failed run. No script stdout appears. The
submitted transcript stays byte-identical.

The USER execution dispatch in `src/toas/step.py` validates an inline
`script` before dispatching `shell_script`. This excludes the separate
path operand emitted by the save-and-run fence. Confirm the launch
boundary before changing validation so the saved file is the source that
executes and USER and assistant authority remain distinct.

## Acceptance

- Fresh USER Bash save-and-run emits a successful write and run with
  `hello` in script stdout, leaves the exact 17-byte workspace file, and
  records the staged path and both successful operations in the journal.
- With `mode=append`, the run reads and executes the complete saved file.
  Use a case where running just the append fragment cannot pass.
- Preserve the authored transcript, prior journal bytes, the distinction
  between USER intent and assistant capabilities, and existing direct
  USER Bash behavior. Include a public regression and the full gate.

## Closure

Verified the ordinary and append failures at `5d96bc30` with public CLI
regressions. The direct USER executor now launches the saved path with the
existing file launcher, resolves the file against the workspace separately
from the process cwd, and records the existing file in the result. The same
USER process path preserves live output and the default merged stream
behavior. Script validation shares source-form checks with the registry.
Assistant grant enforcement continues on the assistant execution path.

Fresh macOS CLI runs inspected both successful operations and the staged path
in the journal. The append arm depended on a variable in the pre-existing
file and verified that the interpreter received the actual script path with
an independent cwd. A plain inline USER fence also ran. The saved bytes,
authored transcript and prior journal prefix matched exactly. The full
`scripts/check.sh` gate passed with 4,886 unit tests, nine skips, 100% statement
coverage, 17 acceptance scenarios, Ruff and mypy.
