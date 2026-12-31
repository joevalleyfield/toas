Filed as: 261230-bind-approval-to-launch-env
FKA:
AKA: command decision environment drift
Legacy index:
keywords: runtime, implementation, correctness, authority, policy, config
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


## Resolution

Decided (cycle). The grant boundary records a salted digest of the prepared
launch argv, full environment and policy-visible overrides. The review lists
active profiles, applied bindings, session keys and effective set/unset keys.
Automatically injected head and turn IDs vary as replies are adopted.
Explicit assignments to those names remain covered. Other inherited changes
require a new review. The original tool request supplies the exact operation.
The denial metadata, inbox and offline review hide call-local values.
Authored transcript and request records retain the original text.

An adopted reply requires its original source on the submitted branch.
An explicit standalone USER command can still name a historical operation.
Repeated approvals within one turn are reserved before the first launch.
Subsequent turns consult durable command requests. Legacy records without
launch evidence require a fresh decision.

## Verification

On 12cf48e5 the fresh CLI reproduction printed v2 after config drift. An
edited call with an intact marker launched the old request, and a duplicate
approval in one USER turn launched twice. After the fix, fresh inbox and
offline runs refused profile drift and edited call-local arguments, including
forced offline resume. Both paths accepted fresh IDs and produced exactly
one marker line with the new values. Repeating the old ID left it intact.
Deny produced no marker. The journal prefix stayed byte-identical. The
profile canary was absent from the journal and both reviews. The authored
call-local canary was absent from the denial and notification.

Regression coverage includes both direct aliases, binding, host and PATH
drift, session declarations and unsets, explicit provenance overrides,
missing evidence, operator role and duplicate approval. The fresh-process probe also verified
that a subsequent ordinary operation was still denied.

`scripts/check.sh` reached 100% coverage. The non-colocated scratch
workspace lacks `.git`, so `test_validate_all_releases_passes_on_real_repo`
failed on `git tag` with exit 128 and "fatal: not a git repository (or any
of the parent directories): .git". Excluding that one test yielded 6,112
passed and 10 skipped with 100% coverage. The timing gate, 18 acceptance
tests (one skipped), Ruff, formatting, mypy, workboard and metrics passed.
The PM verifies release tags in the primary checkout.

## Release Note

One-shot approvals now check the reviewed launch environment and refuse
stale commands before execution. Inbox and offline reviews show environment
effects without copying private values.
