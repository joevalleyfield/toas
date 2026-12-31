Filed as: 261231-effective-env-inspection
FKA:
AKA: /env show; model environment inspection
Legacy index:
keywords: runtime, implementation, active, correctness, config, shell, policy
Parent: `261230-scoped-named-environments`

# Inspect the effective environment before launching a command

## Intent

An operator and a model need to identify the profile and declarations
that will affect a child process. Show the effective pre-binding settings
and identify conditional bindings while protecting values. Model inspection
is read-only and uses the runtime's selected scope.

## Reproduction

On `0df7fb63`, put this in `toas.toml` in a disposable workspace.

```toml
[shell.environment]
mode = "replace"
active = ["boost"]
[[shell.environment.profiles]]
name = "boost"
variables = { PATH = "/usr/bin:/bin", BOOST_ROOT = "profile" }
path_prepend = ["/dll"]
```

Write `session.md` and run `toas step --offline --session session.md`.

```text
## TOAS:USER
/env set BOOST_ROOT ignored
/env set PATH /ignored
/env show
$ /usr/bin/printenv PATH BOOST_ROOT
```

The view credits session sets as winners but the child uses
`/dll:/usr/bin:/bin` and the profile's BOOST_ROOT. Replace mode skips
session overrides. Under inheritance a later profile PATH assignment
also resets earlier PATH contributions.

## Acceptance

- Follow launch precedence across profiles and session edits, including
  PATH resets, Windows case identity and binding-specific replacement.
  Distinguish ignored declarations from effective ones.
- Expose redacted list and show to the model through the normal tool
  surface. Exclude values, paths, raw config and transcript text. Respect
  gated and accepted state. Leave activation and grants to the parent.
- Inspect live output, journal and follow-on launch after unuse, edits
  and continuation. Verify rejection of writes and the full check.

## Resolution

The view uses the launch selection order and session override rule.
A later PATH assignment resets earlier contributors. Replace mode ignores
session variable and PATH edits, retaining profile selection. The view
identifies bindings as conditional on the outer executable and explains
the effect of a matching replace binding.

The read-only `env` tool takes `action: list` or `action: show`. It uses
the runtime's scoped policy and accepted action names, with values, paths,
source locations and transcript content omitted. It refuses mutation,
redirection, hidden execution and contexts without resolved scope, including
policy-gated execution. State and channel inspection follow their actual
execution scope. Profile activation stays with the operator.

## Closure evidence

Fresh offline CLI steps confirmed profile selection and PATH resets,
session unuse and unset, branch edits and the successor's inherited key.
A direct bounded `printenv ONLY` matched an exact replacement binding.
The loopback native request advertised only list and show, and tool results
and the next request omitted configured canaries. Policy-gated inspection
returned unavailable. Submitted files and journal prefixes were preserved.

Public regression tests cover mixed-turn failure, Windows key identity,
channel and state execution, visibility, mutation and redirection.
The scratch workspace lacks Git tags for release validation. The primary
checkout owns that final check.

## Release Note

Use the read-only `env` tool to inspect profiles and effective settings
without exposing paths or values. `/env show` now reports PATH resets,
ignored session overrides and conditional executable bindings.
