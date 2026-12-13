# Determine how to carry source prompt choice across handoff

Filed as: 261212-handoff-reuse-code-fences-prompt
FKA:
AKA: successor code-fences seed, handoff prompt reuse
Legacy index:
keywords: runtime, investigation, inception, usability, handoff, prompts

Related: `261211-deliberate-handoff-restoration-and-user-toas-md`

The operator reports that a handoff from a code-fences session loses its
code-fence guidance and requires reseeding the successor. Reproduction is
pending. The [continuation documentation](../../docs/compaction-projections.md)
says the successor starts with the configured seed, so the report may expose a
gap between source-prompt continuity and current configuration semantics.

Compare the source and successor system turns and model-facing projections
after adopting a handoff from an explicitly seeded code-fences session.
Repeat with the workspace seed configured to code-fences. Determine whether
the configured seed is dropped or the successor applies it as documented.
If configuration works, establish how source prompt identity should interact
with an explicit successor seed before proposing a behavior change.

## Reproduction (2026-12-12)

Reproduced via fresh CLI `uv run toas session continue --predecessor ... --name successor` in isolated temp workspaces (against `session_rotation.py:401`, which resolves `prompt_ref = config.session.bootstrap_prompt_ref`):

| Arm | Source `bash exec` | Successor `bash exec` | Successor `<lang> write path=<dest>` | Successor `error_focus` |
| --- | --- | --- | --- | --- |
| Arm 1: explicit `code-fences` source, default config | `True` | `False` | `False` | `False` |
| Arm 2: `[session] bootstrap_prompt_ref = "code-fences"` | `True` | `True` | `True` | `True` |

**Finding:** Configured `bootstrap_prompt_ref` is not dropped; `continue_session` applies it as documented in `docs/compaction-projections.md`. The loss occurs when a session was explicitly seeded with `code-fences` without updating `config.session.bootstrap_prompt_ref` (which defaults to `session-start/templates/pragmatic-default_v2`).

**Open design decision:** When continuing a session whose predecessor used a different seed than `config.session.bootstrap_prompt_ref`, should `session continue`:
1. keep reading `config.session.bootstrap_prompt_ref` (current behavior; add explicit warning/hint when predecessor seed differs, or an optional `--prompt-ref` override),
2. carry the predecessor's recorded seed ref forward unless overridden by `--prompt-ref` or `/config set session.bootstrap_prompt_ref`, or
3. record the seed ref on the predecessor's initial turn/event so `session continue` can detect mismatches deterministically either way?

## Pre-Decision Discovery: Mid-Session `/prompt code-fences` (2026-12-12)

Inspected `.toas/session-261212-1018-re-observe-repository-state-after-runtime-restart.md` and `.toas/events.jsonl`:

- At line 1032, the operator ran `/prompt code-fences`. It rendered the full prompt inline inside a `## TOAS:USER` turn (`### RESULT [golf.p1.o1 OK slash_command 17.3k]`).
- `handle_prompt_command()` (`src/toas/runtime/operator_command_prompts.py:71-78`) returns only the rendered text plus `{"transcript_render": "raw", "transcript_inert": False}`. It emits **no** durable `config_override` or `prompt_ref` record.
- `.toas/events.jsonl` line 20 contains the plain `user` message text (`/prompt code-fences`) with no structured prompt identity metadata; no `session_successor` or `config_override` record references `code-fences`.
- `session_rotation.py:399-401` already computes `config = apply_overrides(file_config, active_config_overrides(events, head_id=continuation_parent_id, lineage_ids=lineage_ids))` and reads `prompt_ref = config.session.bootstrap_prompt_ref`.

### Moving pieces if we make the later seed prompt prevail

1. **Record the active seed ref durably on `/prompt <seed-ref>`** (branch-scoped `config_override` for `session.bootstrap_prompt_ref`, or a dedicated durable seed record; reusing `config_override` plugs straight into `session_rotation.py:399-401` with zero new sidecar state and respects branching/history edits).
2. **Scope which `/prompt` calls count as seed updates** (e.g., exact session-start/template refs such as `code-fences` / `default` / `state-swe` / `session-start/templates/...`, not browse listings or protocol fragments).
3. **Edge case to decide before editing:** Should *every* `/prompt <seed-ref>` rendered into a `USER` turn update `session.bootstrap_prompt_ref` for the branch, or should inspection be separated from adoption (e.g., `USER` turn sets it vs `CONTROL` turn / flag only inspects)? Also decide whether `--mode` / `--constraint` passed to `/prompt` should ride along into `prompt.mode` / `prompt.constraints`.

## Resolution (2026-12-12)

Updated `handle_prompt_command()` in `src/toas/runtime/operator_command_prompts.py` so that when `/prompt <ref>` resolves via `parse_prompt_ref()` to an exact `session-start/templates/...` template and renders into a non-`CONTROL` turn, it emits `config_update = {"session": {"bootstrap_prompt_ref": resolved_ref}}`. `_apply_config_updates` persists that as a branch-scoped `config_override` record, which `session_rotation.py:399-401` already reads on `toas session continue`. `CONTROL` turns, browse listings, and non-template fragments stay read-only.

Verified:
- Unit test in `tests/test_step.py::test_operator_prompt_shortcuts_render_templates_and_state` (274 passed; asserts `config_update` on `USER` `/prompt code-fences` and absence on `CONTROL`).
- Fresh end-to-end CLI flow (`toas step` on `/prompt code-fences` with default config → `.toas/events.jsonl` records `config_override` for `session.bootstrap_prompt_ref` → `toas session continue` → successor contains `bash exec`, `<lang> write path=<dest>`, and `error_focus`).
- `uv run ruff check src tests` and `uv run mypy src/` both pass.

Independent CLI replay on `61ef4427` confirmed that an exact USER
`/prompt code-fences` and a workspace bootstrap setting each produce a
successor with Bash execution and write-fence guidance. The same command in
a CONTROL turn rendered the prompt for inspection and left the successor
on the default seed. All three continuations preserved the authored
predecessor bytes and the existing journal prefix.
