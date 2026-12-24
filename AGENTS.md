# TOAS Agent Notes

## Portable and local runners

Use `uv` directly in shared scripts and instructions so they work in Codex
Cloud and other clean environments. The local `.codex-local/bin/uvt` wrapper
is a developer-machine convenience that sources a machine-specific declutter
environment; use it only for local runs that need that environment.

## jj Workflow

- `jj commit` = `jj describe && jj new` — the working copy `@` is empty by default.
- Never do `jj abandon @` — that's wrong. If you want to go back, do `jj edit @-`.
- To verify the last commit: `jj diff --git -r @-`.
- To see the commit itself: `jj show --git @-`.

## Purpose

TOAS is a transcript-oriented operator over append-only durable history.

One practical motivation for the project is to make a locally available but obnoxious model workable by surrounding it with better transcript control, durable history, projection, and repair semantics.

The important split is:
- `session.md` is the user-controlled working transcript
- `events.jsonl` is canonical durable state
- `toas step` accepts transcript state, synchronizes it into history, and resolves one layer of consequence

The system is not a hidden loop.

## Current Model

### Message events

Message events are graph-native history entries with:
- `id`
- `parent`
- `role`
- `content`
- `metadata`

They live in message-event space only.

### Control records

Non-message operator state includes:
- `jump`
- `head`
- `anchor`

### Tool records

Callable message events can produce:
- `tool_request`
- `tool_result`

`RESULT` blocks are projected output, not durable message events.

Explicit user shell shorthand at the frontier, written as a final `$ ...` line, is executed through a separate user-intent path. It still records `tool_request` / `tool_result` facts using the `shell` shape, but it is not subject to the bounded policy of the model-addressable registry `shell` tool.

### Model-call records

Generation can produce:
- `llm_call` records with projected request messages
- success payloads with response content
- failure payloads with explicit error text

## Current CLI Surface

- `toas step`
- `toas daemon [start|stop|status]`
- `toas jump <bind_index>`
- `toas head <head_id>`
- `toas heads`
- `toas transcript [head_id]`
- `toas llm-input [head_id]`
- `toas prompt <kind>/<version>`
- `toas prompts [prefix]`
- `toas history [limit]`
- `toas rebuild [head_id]`

Search result projections use one compact inert block for the complete result
set, grouping matches by workspace-relative path:

```python block_id=ib_abc123
src/toas/cli.py
    436: def main():

tests/test_cli.py
    1091: assert "search" in out
```

## Compact Tool Output Protocol

Tool output should use one outcome line and the fewest inert blocks needed to
preserve distinct semantics. Group repeated paths or records inside a block;
use a stable `block_id` only for importable/replay-safe content. Keep separate
blocks when their meaning differs (for example shell stdout versus stderr).

| Tool | Compact shape | Current decision |
| --- | --- | --- |
| `get_structure` | group symbols under each relative path | high-volume candidate; defer a renderer change until an observed consumer need |
| `code_survey` | bounded ranked sections for files, functions, and classes | already bounded by `top_n`; defer further grouping |
| `shell` | one outcome line plus separate stdout/stderr blocks | preserve stream separation; do not infer file grouping from arbitrary commands |
| `read_file` | one importable file/range block | preserve path, range, and stable ID for replay safety |
| `replace_block` | changed-range summary plus bounded preview | preserve the current preview-oriented form |

## Runtime Mode Semantics

- `TOAS_RPC_MODE=off`: CLI-pure local execution; no daemon RPC path.
- `TOAS_RPC_MODE=auto` (default): prefer daemon RPC when endpoint is present; fallback to local on RPC errors.
- `TOAS_RPC_MODE=on`: force RPC attempt first for routed commands; fallback remains explicit on RPC failure paths.

Keep the mode boundary explicit in code paths and tests:
- local behavior must remain available and parity-safe
- RPC behavior must preserve stdout/history contracts
- Vim persistent channel should be treated as a transport optimization, not a semantic fork

## Key Invariants

- Never mutate prior history entries.
- Never treat non-message records as part of message-event numbering.
- Editing prior transcript-aligned content means branching, not undo.
- Continuation from a non-tip lineage must use explicit parentage.
- Adjacent user message events are concatenated only at model-input projection time.
- Keep message events, control records, tool records, and model-call records distinct.
- Keep direct user intent distinct from model-addressable capability, even when they share result shapes.

## Task Naming

New task files: `tasks/open/YYMMDD-short-intent.md` — see `tasks/README.md` for the convention and continuity fields (`Filed as:`, `FKA:`, `AKA:`, `Legacy index:`).

## Project Management Intake

For PM triage, read [the task workflow](tasks/README.md) and check the local
[intake directory](tasks/in/README.md) alongside the workboard before selecting
the next issue. List `tasks/in/` directly because incoming notes are ignored
by version control. Give each incoming note a tracked disposition in that
triage pass. Act or defer in `tasks/open/`. Record rejections in `tasks/closed/`.

## Important Files

- [README.md](README.md)
- [docs/vision.md](docs/vision.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/runtime-ownership.md](docs/runtime-ownership.md)
- [docs/runtime-direction.md](docs/runtime-direction.md)
- [src/toas/operator_api.py](src/toas/operator_api.py)
- [src/toas/runtime](src/toas/runtime)
- [src/toas/tools_cluster](src/toas/tools_cluster)
- [src/toas/daemon](src/toas/daemon)
- [src/toas/cli.py](src/toas/cli.py)
- [src/toas/graph.py](src/toas/graph.py)
- [src/toas/llm.py](src/toas/llm.py)
- [src/toas/prompts.py](src/toas/prompts.py)
- [src/toas/step.py](src/toas/step.py)
- [src/toas/tools.py](src/toas/tools.py)
- [src/toas/transcript.py](src/toas/transcript.py)
- [tests](tests)


## Implementation Bias

When extending the system:
- prefer new durable records over sidecar state
- keep the CLI thin
- keep storage concerns in `graph.py`
- keep runtime/operator semantics in `src/toas/runtime/`
- treat `step.py` as a legacy/session-help facade unless the change is explicitly
  compatibility-surface work
- keep model transport in `llm.py`
- keep tool semantics in `src/toas/tools_cluster/`
- treat `tools.py` as the public registry facade, not the default home for new
  tool behavior
- keep daemon/RPC code as transport adapter work rather than semantic ownership
- keep prompts as explicit library material, whether file-backed or dynamically rendered from live runtime state, and never as hidden runtime policy
- use [docs/runtime-ownership.md](docs/runtime-ownership.md) as the routing guide
  when choosing where new code belongs

When structuring code and refactors:
- **No pass-through middlemen**: Never add a 1:1 wrapper function or intermediate module whose only job is to forward arguments to `render_template()`, a registry, or another helper.
- **Diverge on data, converge on instantiation**: Use lookup tables (`dict` / tuple of descriptors) instead of cascading `if/elif` chains. When branches differ only in parameters, bind those variables in the branch and converge on a single validation and result/record instantiation at the end.
- **Tabular declarations over vertical boilerplate**: Format descriptors, dispatch maps, and repeated call sites as compact 1-line table rows rather than multi-line keyword blocks.
- **Test public seams, not private `_` helpers**: Exercise behavior through the public entrypoint so tests do not calcify internal helper signatures or block later simplification.
- **Refactors replace; they do not accumulate**: Check `jj diff --stat` before closing a refactor or extraction. Do not leave compatibility shims or parallel duplicate test suites behind when existing tests already cover the public contract.

## Suggested Change Workflow

When the seam is not yet obvious, prefer a short spike first to locate the
real ownership boundary, invariant, or failure mode. Once the seam is clear,
prefer a red/green/refactor cadence:

- write or tighten a targeted failing test
- make the smallest production change that gets back to green
- refactor production code and tests while staying green

This is guidance, not a rigid rule. In practice, "spike, then TDD" is often a
better fit for TOAS than either pure upfront TDD or broad implement-then-test
work, especially when lightweight-model mistakes or exploratory attempts help
surface the actual seam.

## Task/Commit Discipline

- Commit descriptions should use the repo's conventional style:
  `type(scope): summary` when scope helps, otherwise `type: summary`.
- Prefer concise lowercase types such as `feat`, `fix`, `docs`, `refactor`,
  `test`, `tasks`, `chore`, `perf`, or `build`.
- If a change primarily opens/closes/retitles tasks or updates
  `tasks/WORKBOARD.md` / `docs/roadmap.md` as task-tracking surfaces, prefer
  `tasks:`.
- Prefer `docs:` when the change reaches further into contributor or
  product-facing documentation beyond task-tracking surfaces.
- Any repo-modifying work must have an associated task in `tasks/open` (or an explicit task created as part of the same change).
- Any commit that materially achieves ends called for by a task must update that task file in the same commit to stitch task status/progress to the code or docs change.
- Task-threading belongs in task files and generated `tasks/WORKBOARD.md`
  sections, not in `docs/roadmap.md`. Do not update the roadmap merely because
  a task was opened, closed, or brought into focus; run the workboard sync when
  task files move or task metadata changes.
- Still visit `docs/roadmap.md` and the manually curated `tasks/WORKBOARD.md`
  sections periodically so strategic drift is caught. Use a cheap trigger:
  when starting the first task with a new `YYMMDD` date identifier, skim those
  surfaces and either refresh stale claims or explicitly leave them alone.
- When starting a new task and the working copy already contains unrelated
  edits, stop and classify them before doing more work. If those edits are
  already coherent, verified, and closure-shaped, ask whether to commit them
  first; prefer that cheap commit over mixing in a new task and later teasing
  paths apart. If they are not ready, name that explicitly and keep the new
  task's edits isolated.
- Prefer the `requirements parent / gap-closing follow-ons` pattern (see [tasks/README.md](tasks/README.md)) when one
  task is primarily defining a user-facing model, contract, or mismatch matrix.
  Keep that parent task focused on design truth; open narrower follow-ons once
  one seam has a clear owner, acceptance shape, and test story.
## Verification

Run the full check (pytest with 100% coverage, acceptance tests, `ruff`, `mypy`, workboard invariants, and Pylint design-metric ratchet) before committing:

```bash
./scripts/check.sh
```

For faster iteration on the full sweep (~18s vs ~62s serial), run the stages with xdist:

```bash
uv run pytest -n 12 -q
uv run pytest tests/acceptance -m acceptance --no-cov -q
uv run ruff check src tests
uv run mypy
```

*(Note: under `-n 12`, `tests/vim/test_vim_terminal.py` emits `os.forkpty()` multi-threaded `DeprecationWarning`s; if it ever flakes, pass `--ignore=tests/vim` with `-n 12` and run `tests/vim` serially.)*

Or run pytest directly during iteration:

```bash
uv run pytest
```

For focused coverage on a refactor slice, use the targeted helper so a narrow
test run measures only the named coverage sources instead of inheriting the
repo-wide pytest coverage addopts:

```bash
uv run python scripts/targeted_coverage.py \
  --cov toas.runtime.local_request_handler_edges \
  --fail-under 100 \
  --max-missing-files 0 \
  -- tests/test_runtime_local_request_handler_edges.py -q
```

### Mechanical vs. Operator-Perspective Verification

Passing `./scripts/check.sh` and achieving 100.00% statement coverage are
necessary mechanical prerequisites, but they are not sufficient on their own.
Tests only assert what the author thought to check; they can easily canonize
flawed, incomplete, or amputated contracts.

Whenever a change touches user-facing surfaces, transcript formats, prompt
templates, protocol representations, or CLI output:

1. **Mandatory End-to-End Artifact Inspection**:
   Run the actual command (e.g. `toas prompt ...`, `toas step`, or transcript
   renderers) and inspect the concrete generated output before closing the
   task. Do not rely solely on unit test assertions, mocks, or synthetic fixtures.
2. **Adopt the Operator's Perspective**:
   Step into the operator's shoes and actively critique the rendered output
   from their point of view before declaring the work complete:
   - Does this output fulfill the promises made in its instructions, schemas,
     and documentation?
   - Is it completely self-describing, or does it leave hidden assumptions or
     hallucination traps for models and human operators?
   - Are contracts and schemas explicit, cohesive, and ergonomically sound?
   Evaluate the artifact critically as an operator before concluding that the
   work is complete.

### Reading Mechanical Gates as Design Sensors

The 100.00% coverage gate and the Pylint design-metric ratchet
(`scripts/check_metrics.py`) are design sensors, not games to paint numbers
green. Treat gate friction as a smell in production code rather than an excuse
to bypass callers or shuffle lines around:

- **Unreachable through the public seam**: An upstream parser, lookup table, or
  caller already enforces the invariant. Delete the redundant inner guard
  instead of bypassing the caller to test it.
- **Requires N near-identical tests or repeats the same logic across branches**:
  Validation, formatting, or instantiation is duplicated. Collapse the
  duplicate logic and converge on one shared path so one invariant has one
  home and one test.
- **Only reachable via synthetic test fixtures**: You built speculative
  generality or an unused fallback. Delete the capability until a real caller
  needs it.
- **Trips `max-args`, `max-locals`, `max-branches`, or `max-module-lines`**:
  Do not merely relocate the complexity into private single-caller wrappers or
  circular reach-back imports with net-more lines. Collapse duplicate logic,
  thread shared typed dataclasses across callers (grouped by concern and change
  frequency), and move misplaced responsibilities to their real owner.

### Cross-Platform Surfaces (Windows and msysgit)

CI runs the full 100% coverage suite on `ubuntu-latest`, `macos-latest`, and
`windows-latest`. Treat Windows as two distinct surfaces rather than one, and
think through both explicitly whenever code or tests touch paths, line endings,
subprocesses, Vim, or environment variables:

- **Native Windows**: Win32 Python (`C:\...`, backslashes), native Windows Vim,
  CRLF default text mode, and `USERPROFILE` for `Path.home()`.
- **msysgit (Git Bash / MSYS2)**: `MSYS Bash → MSYS Vim → native Win32 Python`
  is a primary supported workflow (see `tests/vim/README.md`). MSYS tools emit
  POSIX paths (`/c/...`, `/tmp/...`) and `MINGW*`/`MSYS*` `uname` output, and
  JSON/channel payloads do not receive MSYS argv path conversion. Note that
  `windows-latest` CI runs the `pytest` Vim suite against native Windows Vim and
  only a single MSYS Vim smoke, so green CI alone does not prove MSYS
  interoperability.

Concrete checks before finishing:

- **Line endings**: Decide whether LF is part of the contract (canonical
  state/wire bytes, byte-count or byte-preservation fixtures → explicit
  `newline="\n"` or binary I/O) or native text is expected.
- **Paths & contracts**: Account for both drive-letter/backslash paths and MSYS
  `/c/...` paths. If production code rejects a valid Windows or MSYS path (e.g.
  in grants, quoting, or transport), fix or explicitly scope the production
  contract rather than working around it in a test.
- **Home & `win32` coverage**: Override `USERPROFILE` alongside `HOME` when
  isolating `Path.home()` in tests, and verify that any `win32`-skipped test
  does not leave a production branch uncovered on Windows.
