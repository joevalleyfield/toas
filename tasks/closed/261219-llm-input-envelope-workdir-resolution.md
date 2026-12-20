Filed as: 261219-llm-input-envelope-workdir-resolution
FKA:
AKA: llm_input_messages envelope workdir cwd isolation; active model target unavailable
Legacy index:

keywords: runtime, bugfix, historical, contract, config

Related: `261218-ci-checkout-tags-and-local-mimic`

# Resolve `llm_input_messages(..., envelope=True)` Config From `events_path` Workspace

## Intent

Resolve workspace configuration in `llm_input_messages(..., envelope=True)` from the target `events_path`'s workspace rather than `Path.cwd()`, so cross-workspace `toas llm-input --envelope --events ...` calls and pytest runs in developer checkouts with an untracked `.toas/config.toml` do not read the wrong workspace config.

## Reproduction

Observed on 2026-12-19 in `/Users/tim/Documents/Projects/toas` during `./scripts/check.sh` (at `74f76877`) while `.toas/config.toml` contained `target = "qwen38"` referencing a user-home endpoint (`endpoint = "local"` in `~/.config/toas/config.toml`):

- `tests/test_operator_api.py::test_llm_input_envelope_with_sources_uses_selected_anchor`
- `tests/test_operator_api.py::test_llm_input_envelope_prepends_packet_system_message`
- `tests/test_operator_api.py::test_llm_input_envelope_without_artifacts_matches_core`

All three failed with:

```text
src/toas/runtime/model_invocation_contracts.py:307: ValueError: active model target unavailable: qwen38
```

## Root Cause

- `tests/conftest.py` (`isolate_user_config`) isolates `HOME`/`XDG_CONFIG_HOME` so user-level endpoints are hidden during pytest.
- `tests/test_operator_api.py` passes `events_path = tmp_path / ".toas/events.jsonl"` without `monkeypatch.chdir(tmp_path)`.
- `src/toas/operator_api.py:651` (`llm_input_messages`) calls `config_from_discovered_paths(workdir=Path.cwd())` instead of deriving `workdir` from `events_path` (unlike `operator_api.py:820`), pulling in the live checkout's untracked `.toas/config.toml`.

## Acceptance Criteria

1. `llm_input_messages(..., events_path=..., envelope=True)` resolves project config from `events_path`'s workspace (matching other `events_path`-scoped `operator_api` entrypoints).
2. `test_llm_input_envelope_*` tests pass even when the invoking CWD contains an untracked `.toas/config.toml` pointing at a user-home model target, and `toas llm-input --envelope --events <other-repo>/.toas/events.jsonl` honors `<other-repo>`'s config.

## Resolution (2026-12-19)

Verified both the reported configuration leak and a related active-channel leak.
An explicit target journal now determines workspace config and the base for its
configured or bound transcript path, while preserving head/source selection and
read-only history. Both `.toas/events.jsonl` and legacy `events.jsonl` layouts
are covered by the regression.

The task’s stated CLI invocation is contradicted by actual behavior: `--events`
is unsupported (`unknown option: --events`), and the public CLI already selects
its journal from the current directory. The supported cross-workspace entry
point is the explicit `events_path` operator API. No new CLI flag is necessary
for this fix (decided this cycle). Actual CLI inspection from two working
folders verified a deliberately unavailable caller route still fails locally,
while the target workspace correctly prints `[m_a*bcdef1]` before the target
history; its core view lacks the prefix. The cross-workspace API returned the
same envelope and later the target's unsaved active-channel draft, with journal
bytes unchanged. The caller's own open channel no longer leaks into this view.

Full `scripts/check.sh` passed with the local developer config still present:
5,445 tests passed, nine skipped, 100.00% statement coverage, 17 acceptance
tests, timing, Ruff, mypy, workboard invariants, and design-metric ratchet.

## Release Note

`llm-input` operator API envelope inspection now uses the selected journal's
workspace configuration and transcript, including when invoked from another workspace.
