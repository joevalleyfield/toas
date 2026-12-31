Filed as: 261230-scoped-named-environments
FKA:
AKA: scoped named environments and agent env tool
Legacy index:
keywords: runtime, investigation, active, contract, policy, config, shell, authority

# Preserve executable environments across sessions

## Intent

The operator's December 30 intake describes a handoff that preserved the
need for unittestboost DLLs on PATH but lost the directory. Off-cloud uv
cache and venv settings recur too. Let an operator and a model find and
reuse the intended environment without disclosing secrets or widening
execution authority.

## Sequence

1. [Session declarations and continuation](../closed/261230-env-handoff.md)
   preserve PATH changes, inherited settings and unsets through restoration.
   The selected session supplies the changes. The executable binding remains
   the last layer. Generated references require the local journal.
2. [Composable and selectable named environment profiles](../closed/261230-scoped-env-profiles.md)
   reuses `EnvironmentProfile` (variables, path_prepend, path_append) and the
   existing exact/family bindings across session, workspace and user scopes.
   Define precedence, merge/replace, Windows path identity, redacted provenance
   and how active selections travel through continuation. Defer a checked-in
   repo layer until a repo-relative use case exists.
3. Give the model a way to inspect and propose discovered settings. The
   [Read-only list/show](../closed/261231-effective-env-inspection.md) now
   exposes resolved profiles and winning scopes through the `env` tool.
   The remaining proposal covers session use/unuse of predefined profiles
   and non-sensitive session variables or in-workspace
   PATH additions. Require approval through policy or a decision pause for
   external paths, loader, interpreter or proxy variables and workspace
   definitions or saves. Reserve user/global writes for the operator.
   Before enabling this, check actual profile contents, indirect PATH and
   variable effects, policy at launch and the exact payload on resume.
   [One-shot command approval](../closed/261230-bind-approval-to-launch-env.md)
   now checks the prepared environment, including binding effects, on resume.
   A proposal to activate a profile is a separate authority decision. Decide
   whether approval covers one profile definition or future edits to the
   same name. A name-only grant would let a later config edit add a loader
   variable or external directory to an already-approved session. Require
   an explicit policy for that case before exposing model activation.

## Exit

Verify a fresh successor can run with the intended DLL directory or cache
and can show the winning scope without values. Demonstrate that a model
proposal survives review and that a denied or altered proposal cannot
silently change the next launch. Keep operator approvals explicit.
