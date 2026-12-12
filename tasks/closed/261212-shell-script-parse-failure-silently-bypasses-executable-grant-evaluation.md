Filed as: 261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation
FKA:
AKA: shell_script parse failure silently bypasses executable grant evaluation
Legacy index:

keywords: active, bugfix, shell_grants, segmenter, grant-bypass, three-state-return

Related: `261210-declared-output-bounds-parent`; `261212-shell-script-rejects-valid-scripts-containing-nested-quotes-in-command-substitution`

# shell_script parse failure silently bypasses executable grant evaluation

## Intent

`shell_grants.py` returns `[]` for three distinct states (empty script,
mis-spanned span, lex failure). `tools.py:498` reads `[]` as "nothing to check"
and falls through to `run_subprocess_cluster`. Confirmed: under
`ExecutableGrantPolicy(default=False)` with `authority="assistant"` and
`runtime=None`, an unparseable script executes `sh -lc` without any grant check.
Fix: make the three states distinguishable at the type boundary so callers can
fail closed. Reachability from live deployments is a config question, not
answered here.

## Context & Motivation

### The three-state return

`ShellScriptCommandSegmenter.__call__` (`src/toas/shell_grants.py:72-103`)
returns `list[str]` for at least three distinct states:

| state | site |
| --- | --- |
| empty script | `if not stripped: return []` |
| mis-spanned span | no span yields a command |
| lex failure | `except ValueError: return []` (`shell_grants.py:80-81`) |

One value, three meanings. A second caller already reads it differently:
`compound_shell_command_count` (`shell_grants.py:186-189`) maps `[]` to
`max(1, ...)`, i.e. "one command". Two callers, two reinterpretations.

### The caller that treats it as "nothing to check"

`src/toas/tools.py:497-504`:

```python
if hook_decision is None:
    invocations = [[cmd] for cmd in shell_script_segment_commands(script)]
    if runtime is not None:
        invocations.append(argv[:-1])
    for invocation in invocations:
        decision = policy.evaluate(invocation)
        if not decision.allowed:
            raise ExecutableGrantDenied("shell_script", invocation, decision)
```

An empty list means the loop body never runs, `policy.evaluate` is never called,
and control reaches `run_subprocess_cluster`.

### Why the validator's guard does not cover this

`_legacy_shell_allowed_for_authority()` (`tools.py:464-467`) returns `None`
exactly when authority is `assistant` **and** a grant policy is installed.
`_assistant_grant_policy()` (`tools.py:346-347`) returns non-None under the same
condition. The two are mutually guaranteed by construction, so the validator's
`raise` at `src/toas/tools_cluster/shell_ops.py:150` is disabled in precisely the
mode where the grant path becomes the authority.

One defect, two modes:

- **Mode A** (no grant policy): the validator segments and raises `could not
  parse command segments`. Fails closed. Tracked separately.
- **Mode B** (grant policy active): the validator is off, `[]` means zero
  checks, and the script runs.

### `runtime=None` is the documented default, not an edge case

`configured_shell_runtime` (`src/toas/runtime/shell_runtime.py:21-28`) returns
`()` for an empty configured list; its own error text says "empty selects
automatic discovery". `list(()) or None` is `None`, so the `argv[:-1]` fallback
is not appended and nothing remains to evaluate.

Note that `argv[:-1]` is the launcher minus the script operand — the segment loop
is the only script-content check in the path.

### Confirmed reproduction

`.toas/scratch/exploit_deny_all_parse_bypass.py` installs
`ExecutableGrantPolicy(default=False)`, patches the subprocess boundary at the
alias where it is looked up, and asserts the patch bound before observing. The
payload is a single `echo` in both arms:

```
patch bound: OK
PARSEABLE:    ok=False  "tool shell_script disallows runtime: echo (grant policy default)"
              subprocess calls: none
UNPARSEABLE:  ok=True   error=None
              REAL CALL CAPTURED argv=['sh', '-lc', 'echo "count: $(wc -l < "$f")"']
```

The launcher binary is grant-checked in mode B — `tests/test_tools.py` shows
`disallows runtime: /bin/sh -c (grant policy matcher)` — so the bypass requires
`runtime=None`, the case where no argv is evaluated at all.

### Reachability is not answered here

Whether any deployment installs a restrictive grant policy is a configuration
question. `src/toas/cli_policy_commands.py:32` and
`src/toas/runtime/policy_loader.py:101-105` show policies are built from
operator-authored files. Exposure is "an operator writes deny-by-default and one
unparseable script sidesteps it" — narrower than "TOAS has a bypass", and still
the opposite of what a restrictive policy promises.

## In Scope

- [x] Make the three segmenter outcomes distinguishable to callers (distinct return type, sentinel, or exception).
- [x] Fail closed at the grant path when a non-empty script yields no segments.
- [x] Reconcile or explicitly scope out `compound_shell_command_count`'s `max(1, ...)` reinterpretation.
- [x] Regression test from the retained exploit: deny-all policy, `echo` payload, both arms asserted denied.

## Out of Scope

- Replacing or repairing the lexer. That is `261212-shell-script-rejects-valid-scripts-containing-nested-quotes-in-command-substitution`.
- Changing grant policy semantics or the resolution order.
- Deciding reachability in live deployments.

## Acceptance Criteria

1. Under `ExecutableGrantPolicy(default=False)` with `authority="assistant"` and no explicit runtime, an unparseable script is denied and no subprocess call is recorded.
2. A parseable script continues to be denied by the same policy, unchanged.
3. An empty script and a lex failure are distinguishable at the call site that consumes them.
4. `./scripts/check.sh` passes.

## Evidence

- `.toas/scratch/exploit_deny_all_parse_bypass.py` — deny-all bypass, `echo` payload, safe to re-run as a regression test.
- `.toas/scratch/2026-12-12-post-reload-reconciliation.md` — full mechanism chain with retracted framings.

## Resolution (2026-12-12)

Added `ShellScriptSegmentation(status, commands, error)` (`"ok" | "empty" | "parse_error"`) and `segment_shell_script()` in `src/toas/shell_grants.py`, keeping `shell_script_segment_commands()` as a `list[str]` projection and explicitly documenting `compound_shell_command_count()`'s `max(1, ...)` floor as spill budgeting.

Updated `src/toas/tools.py::_run_shell_script` to fail closed before subprocess execution on `status == "parse_error"` (reporting the span and `shell_tokens` cause) and when a script yields no commands with `runtime is None`. Updated `src/toas/tools_cluster/shell_ops.py::validate_shell_script_args` to surface the same parse-error cause in mode A. Moved `src/toas/runtime/matchers.py` to import `shell_script_segment_commands` directly from `..shell_grants` instead of through `shell_ops`.

Verified with unit tests in `tests/test_shell_grants.py` and `tests/test_tools.py` plus re-running `.toas/scratch/exploit_deny_all_parse_bypass.py` (both arms denied, no subprocess calls).
