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
