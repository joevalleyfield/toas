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
