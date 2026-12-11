Filed as: 261210-shell-script-boundedness-heuristics
FKA:
AKA: head tail sed -n boundedness; implicit bounded signal for shell
Legacy index:

keywords: runtime, implementation, usability, follow-on, tooling, shell
Parent: `261210-declared-output-bounds-parent`
Related: `261125-compound-shell-spill-budget`

# Recognize bounding intent in shell and fence scripts

Status: CLOSED; implemented positive-only head/tail/sed -n boundedness detection in shell_ops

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

## Progress and Evidence

- Added `shell_script_has_bounded_intent` in `src/toas/tools_cluster/shell_ops.py`
  with tabular `_BOUNDED_COMMAND_CHECKERS` dispatch for `head`, `tail`
  (excluding `-f`/`-F`/`--follow` and `+N` offsets), and `sed -n`/`--quiet`/
  `--silent` (excluding `-i`/`--in-place`), plus `sh`/`bash`/`zsh`
  `-c`/`-lc`/`-ic` unwrapping for both scripts and `shell` `argv`.
- Promoted `iter_logical_shell_spans`, `shell_tokens`, and `is_assignment_word`
  in `src/toas/shell_grants.py` to public helpers for shared use.
- Wired `apply_shell_spill_options` to set `result["bounded"] = True` on
  detected boundedness without letting compound scaling overwrite thresholds
  when boundedness is detected; explicit `max_lines` declarations from the
  dispatcher still override detected boundedness.
- Verified with parametrized heuristic tests and public-seam `execute_call` +
  `shape_result_content` end-to-end tests in `tests/test_tools_shell_ops.py`,
  plus full `./scripts/check.sh` and live rendered output inspection.
