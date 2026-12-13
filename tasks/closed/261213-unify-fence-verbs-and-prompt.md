Filed as: 261213-unify-fence-verbs-and-prompt
FKA:
AKA: unify fence verbs and prompt
Legacy index:

keywords: surface, decomp, inception, usability, markdown, exec, patch

Related: `260803-language-exec-fenced-block-lane`; `261213-code-fence-native-replace-block-lane`; `261213-fence-shaped-tool-calls`

# Unify fence verbs, retire `persist=true`, and rewrite fence-lane prompt

## Intent

Retire `persist=true` in favor of the orthogonal `write` + `exec` verb pair, store non-`write` `exec` scripts as content-addressed scratch blocks (like spills, never repo artifacts), align `cwd=` / `path=` resolution across `write` and `exec`, and rewrite the fence-lane seed prompt as one cohesive surface.

## Context & Motivation

Right now `src/toas/runtime/executable_fence_lanes.py` exposes two overlapping ways to save a script and run it:
- **`<lang> exec path=<dest> persist=true [overwrite=true]`** (`parse_script_exec_fence`): emits 1 `<lang>_script` call, supports `cwd`-relative `path`, rejects `bash`, has no `append`/`mode=append`, and only accepts `overwrite=true` (not `force=`).
- **`<lang> write path=<dest> exec`** (`parse_write_fence`): emits 2 calls (`write_file`, then `<lang>_script` with `path`/`persist=True` when `composite_persists` is true, `False` for `bash`), supports `bash` and `append`/`mode=append`, accepts `force=` or `overwrite=`, and resolves `write_file`'s `path` relative to workspace root rather than `cwd`.

Meanwhile, `src/toas/tools_cluster/script_artifact.py` currently creates non-persisted scripts with a random `secrets.token_hex(8)` filename inside `cwd` and calls `path.unlink()` in `finally`. That puts ephemeral scripts inside the repo directory during execution and leaves no replayable artifact behind.

The fence-lane seed prompt reflects this incremental history:
- `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` layers `exec`, `cwd`/`path`/`persist`/`overwrite`, spill/preview bounds, and `write`/`ref`/`append`/`stdin`/`out`/`err` chronologically.
- `src/toas/assets/prompts/session-start/templates/pragmatic-fence-read_v1.txt` stitches `action-lane`, `multi-operation-plan-fence-read_v1`, and `guidance/replace-block-indentation_v1` together as separate layers, making the rendered prompt less coherent than the YAML-lane prompt.

## Target Model

One orthogonal verb surface with zero `persist=true`:

| Form | Meaning | Where it writes |
| --- | --- | --- |
| `<lang> exec` | Run code without modifying the repo working tree | Content-addressed scratch block (like spills under `.toas/scratch/`, never a repo artifact; replayable/referenceable by ID) |
| `<lang> write path=<dest>` | Create/update/append a repo file (no execution) | Workspace file at `path=` |
| `<lang> write path=<dest> exec` | Save a repo file **and** run it | Workspace file at `path=` (consistent `cwd=` resolution; works uniformly for `bash`, `python`, `powershell`, and custom `runtime=`) |
| `<lang> replace` *(sibling task `261213-code-fence-native-replace-block-lane`)* | Edit an existing repo file via ordinary fences | Workspace file at `path=` |

Core invariant: **without `write`, `exec` never touches the repo working tree (it runs from a content-addressed scratch block); with `write`, it creates or updates a repo file at `path=`.**

## Settled Decisions

1. **Content-addressed scratch staging**: non-`write` `exec` scripts are staged at `.toas/scratch/sc_<sha256[:16]><ext>` (preserving the language extension for runtimes that inspect it; skipping rewrite if the identical file already exists). Keep `cwd` as the child working directory, and prepend `cwd` to `PYTHONPATH` for Python scratch runs so relative imports keep working even though `sys.path[0]` points at `.toas/scratch/`. Scripts needing `__file__` inside a repo directory use `write path=<dest> exec`.
2. **Symmetric stage-then-run split**:
   - **With `write path=<dest>`**: `write_file` stages the repo artifact at `path=` (sole owner of `overwrite`/`force`/`append`/`mode`).
   - **Without `write`**: a scratch-staging component stages the content-addressed block at `.toas/scratch/sc_<hash><ext>` (never touching `cwd`, never unlinking).
   - **Either way**: the runner has one job — authorize and execute the staged file path in `cwd` (no `persist`, no `overwrite`, no double-write, and `mode=append exec` naturally runs the full appended file).
   - **`bash` (`shell_script`) symmetry**: `shell_script` also accepts a staged file path, reading the final staged file content for `segment_shell_script` validation and launch authorization so `bash` matches `python`/`powershell`/`interpreter` and `bash write path=<dest> mode=append exec` validates the full appended script.
3. **Partial failure & continuation semantics**: default to stop-on-first-failure with explicit per-step `[OK]`/`[ERROR]` outcomes in order, **abiding by any explicit continuation attribute overrides** on the plan or operation. Wire `continue_on_error=true|false` into `_INSTRUCTION_PARSERS` in `executable_fence_lanes.py` so fence headers feed the existing `call["continue_on_error"]` contract (`execution.py` / `step.py`) directly rather than inventing a second mechanism. State clearly in the prompt that if `write` succeeds and `exec` fails, the file is already saved at `path`.
4. **Arc execution order**: keep the runtime refactor and cohesive prompt rewrite in this task, executing in three phases across the arc: (1) runtime/staging/runner refactor here → (2) `261213-code-fence-native-replace-block-lane` → (3) one top-down prompt rewrite here covering all settled verbs.
5. **Phase 1 consistency decisions (`decided (cycle)`)**:
   - **`cwd=` + `path=` on `write exec`**: `path=` is always workspace-relative (matching `write_file`), while `cwd=` is strictly the child execution directory—applied identically to both steps.
   - **`persist=` retirement**: reject `persist=` on fence headers with an explicit diagnostic (`persist attribute is retired; use \`write path=<dest> exec\` to save and run a script`) and remove `persist`/`overwrite` from runner tool schemas.
   - **Launch authorization**: `prepare_script_launch` and `_run_shell_script` authorize the exact final staged path and full file content *before* writing any scratch file or executing.

## Open Decisions Before Leaving Inception

1. **Multi-fence arbitration interaction**: `session_step_edges.py` already wraps multiple active fences as `{"plans": [...]}`; verify `continue_on_error` propagation across multi-plan turns when Phase 2 (`replace`) lands.

## In Scope

- [x] Settle Phase 1 runtime decisions (`cwd`+`path` rule, `persist=` rejection diagnostic, pre-write launch authz).
- [x] Extract symmetric staging (`script_artifact.py` scratch stager for non-`write` `exec`; `write_file` for `write`) so runners only authorize and execute staged paths, including staged-path support in `shell_script` with full-file `segment_shell_script` validation.
- [x] Stage non-`write` `exec` scripts at `.toas/scratch/sc_<sha256[:16]><ext>` and prepend `cwd` to `PYTHONPATH` for Python scratch runs.
- [x] Wire `continue_on_error=true|false` into `_INSTRUCTION_PARSERS` so fence headers feed the existing execution continuation contract.
- [x] Unify `write path=<dest> exec` behavior across `bash`, `python`, `powershell`, and custom `runtime=`, eliminating `persist=true`, double-writes, self-collision, and the `mode=append` fragment execution bug.
- [x] Rewrite `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` (and check composition in `pragmatic-fence-read_v1.txt`) top-down once `261213-code-fence-native-replace-block-lane` lands, with valid 4+ backtick nesting on all examples.
- [x] Verify end-to-end prompt output via `toas prompt ...` and run `./scripts/check.sh`.

## Out of Scope

- Implementing the `replace` verb itself (tracked in `261213-code-fence-native-replace-block-lane`).
- Changing the YAML-lane prompt or removing structured YAML/JSON tool calls.
- Removing `python exec` as an escape hatch for complex programmatic edits.

## Acceptance Criteria

1. Non-`write` `<lang> exec` runs from a content-addressed scratch block under `.toas/scratch/` (never creating/unlinking random files inside `cwd`), and returns a stable referenceable artifact path/ID.
2. `<lang> write path=<dest> exec` handles `bash`, `python`, `powershell`, and custom `runtime=` uniformly with consistent `cwd=` / `path=` resolution and without writing the file twice.
3. `persist=true` is retired from the fence-lane surface and prompt (with a clear diagnostic if still emitted, or clean removal per Open Decision 2).
4. The rendered fence-lane prompt presents `exec`, `write`, and `write exec` coherently in a single top-down structure (and leaves a clean slot for `replace`), with valid 4+ backtick nesting on all examples.
5. `./scripts/check.sh` passes with 100% coverage on touched modules.


## Operator replay — 2026-12-13

Verified at `93b37861` in fresh local CLI processes with RPC off. The rendered
`toas prompt code-fences` teaches the four verbs. A USER `python exec` ran
from `.toas/scratch/sc_ce62a293b2294098.py`, which remained available after
step. `python write path=example.py exec` reported separate successful save
and run operations and left the exact 14-byte script on disk. A retired
`persist=true` header rendered the migration diagnostic. An adjacent
`python search` and `python replace path=example.py` pair changed one line.

The save-and-run RESULT called the saved workspace path “temporary.” The
plain exec RESULT used the same label for the retained scratch block.
Both tool results recorded the actual script path. The scratch execution
also recorded `artifact_id=sc_ce62a293b2294098`. The rejected
`persist=true` input produced no tool request or result.
The [script RESULT follow-on](261213-script-result-artifact-labels.md)
verified the corrected labels against disk and journal records. A separate
[USER Bash save-and-run replay](../open/261213-user-bash-save-and-run.md)
verified that the USER dispatcher rejects the staged path after the write.
That task tracks the execution correction.

## Closure Rationale

Completed across `kxrkysmr` (Phase 1 runtime/staging/runner refactor and `persist=` retirement) and `yovwsmqs` (Phase 3 cohesive top-down rewrite of `action-lane-fence-read_v1.txt` and `pragmatic-fence-read_v1.txt` after `261213-code-fence-native-replace-block-lane` landed). Verified via end-to-end `toas prompt session-start/templates/pragmatic-fence-read_v1`, `pytest -n 12` (100.00% coverage), `tests/acceptance`, `ruff`, and `mypy`.
