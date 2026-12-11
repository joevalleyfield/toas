Filed as: 261210-shell-script-boundedness-heuristics
FKA:
AKA: head tail sed -n boundedness; implicit bounded signal for shell
Legacy index:

keywords: runtime, implementation, usability, follow-on, tooling, shell
Parent: `261210-declared-output-bounds-parent`
Related: `261125-compound-shell-spill-budget`

# Recognize bounding intent in shell and fence scripts

Status: OPEN; follow-on, not started

Detect visible bounding in shell and script bodies (`head -n N`, `tail -n N`,
`sed -n 'a,bp'`) and select the bounded profile, whatever it is configured to
be. Positive-only: no detection means today's behavior. Sits next to
`compound_shell_command_count` in `shell_ops.py`.

Limit: a `tail` pipe discards output before the runtime sees it, so this
only avoids needless spills; it cannot recover eaten output. Pair with the
prompt sentence preferring a declared `max_lines`.

## Acceptance

- `cmd | head -n 200` producing 8 KB renders inline under the bounded profile.
- An unbounded command still uses the default profile.
- Large output past the brake still spills.
