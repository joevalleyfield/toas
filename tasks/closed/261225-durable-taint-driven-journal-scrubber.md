Filed as: 261225-durable-taint-driven-journal-scrubber
FKA:
AKA: durable taint-driven journal scrubber
Legacy index:

keywords: active, tooling, secrets, journal, scrub, history

Related: `261225-proactive-secret-watcher-and-output-elision`

Status: DONE. Claimed and implemented in the 2026-12-25 durable journal scrubber cycle.

# Durable taint-driven journal scrubber

## Intent

Promote the taint-driven journal pruning utility into a durable TOAS tool (`toas scrub` or a first-class script with CLI/API parity) with tests and safety invariants.

## Context & Motivation

When a secret leaks into `.toas/events.jsonl` (for example via shell `xtrace`, `env`, or file-read tool output), manually eliding the secret in `session.md` and continuing already creates a valid, content-addressed clean sibling branch off the last clean ancestor (`m1`). What remains is pruning the tainted subtree and associated audit/control records without breaking message-graph integrity or silently abandoning un-duplicated clean turns.

Dogfooding a scratch scrubber on a real local spill surfaced several concrete requirements that must be preserved in the durable version:
- `tool_result.related_to` points to the clean calling turn (`m1`), not the tainted adopted message (`m_bad`), so taint scanning must inspect all non-message records directly (not only records referencing pruned message IDs).
- `command_result` and `llm_call` (`trace_mode="full"` `payload.messages`) can also carry secret copies and must be scanned and pruned along with orphaned `command_result` / `anchor` / `jump` / `head` / `surface_bind` records.
- JSONL reading must split strictly on `\n` (`newline="\n"`), never `str.splitlines()`, because valid JSON strings containing Unicode/control line separators (`\u2028`, `\u2029`, `\x85`) otherwise fail with false `Unterminated string` errors.
- Hidden terminal input (`getpass`) can receive bracketed-paste wrappers (`\x1b[200~`…`\x1b[201~`); stripping them and reporting needle lengths (never needle text) prevents silent 0-match no-ops.
- Abandoned side-branches inside a pruned subtree should not drown out or block pruning when the active mainline tip (or explicit `--focus-head`) is already clean.

## In Scope

- [x] Decide surface (`toas scrub` CLI subcommand vs. `scripts/scrub_journal.py` reusing `toas.graph_integrity_edges`, `toas.graph_index_edges`, and `toas.history_stitch` ref-field tables).
- [x] Safe needle input only (stdin, `--needle-file`, `--needle-env`, or hidden `getpass` with bracketed-paste stripping); never accept needles on argv and never echo needles or tainted snippets in reports.
- [x] Recursive JSON string scan across message events and non-message records, plus read-only scan and warning for sibling sealed `NNNN-events.jsonl.gz` segments.
- [x] Clean-descendant / restep check with `--focus-head` (defaulting to active mainline tip) so abandoned side-branches do not trigger false blocks, plus optional redacted `--export-restep` output.
- [x] Strict `\n` JSONL parsing with graceful malformed-line reporting and opt-in `--drop-malformed`.
- [x] Atomic rewrite, pre-write `ensure_message_graph_integrity` + zero-hit verification, no-op skip when 0 records drop, and `rebuild_index` refresh for `events.idx`.
- [x] Unit/integration tests covering already-restepped branches, un-duplicated clean descendants, `m1`-attached `tool_result` taint, `llm_call` full-trace taint, `\u2028` strings, malformed lines, and sealed-segment warnings.

## Out of Scope

- Rewriting sealed `.jsonl.gz` archive segments in place (read-only detection + warning is sufficient for the initial version).
- In-place message content editing / hash-chain restitching (manual elision in `session.md` + step already handles clean branching natively).

## Acceptance Criteria

1. Dry-run reports tainted messages, pruned subtree roots, dropped non-message records, sealed-segment warnings, and at-risk clean descendants without ever printing needle text or tainted content.
2. `--apply` refuses to drop at-risk clean descendants on the focused head (unless `--force`), skips writing when 0 records match, validates message-graph integrity + zero remaining needle hits before atomic replacement, and rebuilds `events.idx`.
3. Full `./scripts/check.sh` passes with 100% coverage on new production code.

## Delivery and evidence

Decided (cycle) to expose `toas scrub` as a first-class CLI subcommand and Python API across [history_scrub](../../src/toas/history_scrub.py), [history_scrub_io](../../src/toas/history_scrub_io.py), and [cli_scrub_commands](../../src/toas/cli_scrub_commands.py), wired through [cli_dispatch](../../src/toas/cli_dispatch.py) and [cli_usage](../../src/toas/cli_usage.py), and documented in [capabilities](../../docs/capabilities.md). Shared message-reference tables, backup creation, atomic JSONL replacement, and index-rebuild helpers are factored cleanly in [history_stitch](../../src/toas/history_stitch.py).

Needles are accepted only via `--needle-file`, `--needle-env`, `--needle-stdin` / piped stdin, or hidden `getpass` with bracketed-paste (`\x1b[200~`...`\x1b[201~`) stripping; raw `--needle` on argv is rejected without echoing values, and reports emit only needle lengths, message IDs, roles, record kinds, and counts. Strict `\n` JSONL splitting (`newline="\n"`, `split("\n")`) preserves `\u2028`, `\u2029`, and `\x85` inside valid JSON strings while reporting malformed lines safely for opt-in `--drop-malformed`.

Recursive JSON string scanning prunes directly tainted message subtrees and non-message records (including `m1`-attached `tool_result`, `command_result`, and `llm_call` full traces) plus orphaned control/audit/state records referencing pruned message or request IDs, while scanning sibling `NNNN-events.jsonl` and `NNNN-events.jsonl.gz` segments read-only to emit explicit warnings. Clean-descendant protection defaults `--focus-head` to the active mainline tip so abandoned side-branches do not block pruning, detects already-restepped sibling copies outside ancestor prefixes, exports redacted TOAS transcript markdown via `--export-restep`, and refuses `--apply` on at-risk clean descendants unless `--force` is passed. Before replacing the journal under `journal_write_lock`, `scrub_events_file` skips clean no-ops, validates `ensure_message_graph_integrity` and zero remaining needle hits, writes a timestamped backup unless `--no-backup`, and rebuilds `events.idx` when present.

Verified with [scrub tests](../../tests/test_history_scrub.py) (100.00% coverage across all scrub and stitch modules), fresh-process `uv run toas` CLI verification on the synthetic Workboard clean-sibling + tainted-audit scenario (confirming dry-run inspection, `--apply`, `events.idx` rebuild, `toas heads` / `toas history` / `toas transcript`, and zero needle leakage), plus `tests/acceptance`, `ruff check`, `ruff format --check`, `mypy`, `tasks/scripts/sync_workboard.py --check`, and `scripts/check_metrics.py` (0 new design-metric violations). In the `--no-colocate` `jj` scratch workspace, the full pytest sweep passed 5,895/5,896 tests with 100.00% coverage (39,716/39,716 statements); the sole failure was the pre-existing `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo`, which shells out to `git tag` against `REPO_ROOT` in a non-colocated workspace without `.git`.

## Release Note

Added `toas scrub` to dry-run inspect and safely prune tainted subtrees and audit/control records from `.toas/events.jsonl` while protecting focused-head clean descendants, warning on tainted sealed segments, and rebuilding `events.idx`.
