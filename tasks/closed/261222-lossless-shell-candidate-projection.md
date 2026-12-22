Filed as: 261222-lossless-shell-candidate-projection
FKA:
AKA: extract shell candidate loses cwd and typed controls
Legacy index:
Parent: `260831-transcript-source-reference-operations`
Related: `260907-extraction-execution-boundary`; `261125-allow-temporary-cd-into-subdirectory-for-inspection`

keywords: projection, implementation, active, correctness, shell, extraction, recovery

# Preserve shell candidate parameters when materializing

## Intent

Inspecting and adopting an assistant shell tool candidate should retain its authored working directory, environment, execution bounds and result controls. Use structured YAML when compact shell shorthand cannot encode them.

## Verified failure

At `b43a4826`, in a workspace with `nested/`, the assistant YAML `- tool_name: shell; args: {argv: [pwd], cwd: nested}` followed by `/extract 1` emitted `$ pwd`. Adopting that output printed the workspace root instead of the nested directory. The same renderer is used by automatic shell staging and ignores all argument fields other than `argv` or `script`, plus envelope fields. Capture: `/tmp/toas-extract-shape.Om0QqX`.

## Acceptance

Compact shell rendering is limited to candidates whose controls can be represented by that form; otherwise both auto and explicit shell shape fall back to executable structured YAML. Verify a parameterized shell candidate through extraction, adoption, and execution, preserve normalized parameters and direct-user authority, and verify plain shell commands still compact.

## Completion

The compact renderer now accepts only bare shell argument forms and bare call envelopes. Additional argument or envelope fields select the existing normalized YAML projection, even when `/extract --shape shell` is requested. The displayed YAML itself is the executable candidate, so no warning needs to be inserted into the adopted frontier. Documented the fallback in capabilities and extraction config help.

Verified both auto and explicit shell shape in fresh CLI processes (`/tmp/toas-lossless-shell.vGlqjX/replay.py`): a mixed `exec`/`shell_script` plan retained nested cwd, env, timeout and max-lines fields in both emitted YAML and the actual durable request. The direct user step printed the nested directory and expected environment marker, and both commands succeeded. Each step preserved authored transcript bytes and immutable journal prefix. The same fallback preserves explicit `sh -c` positional arguments (fresh CLI output `POSITIONAL` from `$1`) and XML-repaired `sections: xtrace`. Focused extraction tests cover these cases, shell args, shell script args and envelope controls, with existing plain-compact regressions retained. The normalized `command` alias is allowed beside `argv` since call normalization validates their equivalence.

## Release Note

`/extract` and automatic shell staging preserve working directories, environment overrides, timeouts and other call controls by projecting executable YAML when shell shorthand lacks those fields. The `shell` projection preference uses the same lossless fallback.
