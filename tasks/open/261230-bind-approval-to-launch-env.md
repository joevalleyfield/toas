Filed as: 261230-bind-approval-to-launch-env
FKA:
AKA: command decision environment drift
Legacy index:
keywords: runtime, implementation, active, correctness, authority, policy, config
Parent: `261230-scoped-named-environments`
Related: `261128-pause-for-command-decision`; `261230-mcp-bounded-dispatch`

# Bind one-shot approval to the reviewed launch environment

## Intent

An operator approving a blocked assistant command once should get the same
launch the policy evaluated. The same executable, arguments and directory
can still target a different installation or service after an environment
change. This is a prerequisite to agent environment proposals.

## Reproduction

Verified on b01b0c94 in a fresh local workspace with TOAS_RPC_MODE=off.
In .toas/policy.py import ExecutableGrantPolicy from
toas.runtime.executable_grants and set policy = ExecutableGrantPolicy(default=False).
In .toas/config.toml set [shell] allowed_commands = ["printenv"] and add
[[shell.environment.profiles]] with name = "boost" and variables = {BOOST_ROOT = "v1"}.
Put this in .toas/session.md and adopt the output of toas step.

    ## TOAS:USER
    /env use boost
    /env show

Append the following, then run toas decision --state-dir inbox start 1.

    ## TOAS:ASSISTANT

    ```yaml
    operation: exec
    arguments:
      argv: [printenv, BOOST_ROOT]
    ```

The blocked record names /usr/bin/printenv, argv and cwd. Change only v1
to v2 in config, append a USER turn with /decision allow ID from the pause
and run toas step. Observed [OK] exec with stdout v2. Expected refusal
before launch and an actionable route to a fresh decision.

## Acceptance

Compare what the grant matcher saw with what will actually launch, including
effective profile, binding, session and call-local effects. Show safe review
context, keep raw private values out of new evidence, and reject drift or
insufficient evidence. Verify unchanged approval once, changed context,
denial, explicit retry and ordinary policy checks through fresh processes
with journal prefixes and side effects inspected. Preserve operator edits
and the distinction between a model proposal and an operator decision.
