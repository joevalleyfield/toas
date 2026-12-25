Filed as: 261225-proactive-secret-watcher-and-output-elision
FKA:
AKA: proactive secret watcher and output elision
Legacy index:

keywords: active, feature, secrets, redaction, elision, runtime

Related: `261225-durable-taint-driven-journal-scrubber`

# Proactive secret watcher and output elision

## Intent

Detect and elide or block secrets at the tool/command output boundary before they enter events.jsonl or session.md.

## Context & Motivation

Today TOAS only redacts `/config secret set llm_api_key ...` lines (`redact_secret_lines` in `src/toas/runtime/session_step_edges.py`). Secrets spilled by shell `xtrace`, `env`, or file-read tool calls land directly in `tool_result` / `command_result` records, `session.md`, and `llm_call` traces, requiring post-hoc journal scrubbing (`261225-durable-taint-driven-journal-scrubber`).

A proactive watcher at the tool/command output boundary can prevent most spills from ever being written to durable history—without storing raw secret values in repo configuration—by layering three mechanisms:
1. **Exact-value runtime watcher (zero stored entropy, zero false positives):** Configure *references* (env var names, keyring refs via `toas.secrets`, or local secret-file paths), resolve their current values in memory, and elide exact occurrences before `events.jsonl` / `session.md` writeback.
2. **Generic format matchers (zero secret-specific entropy):** Built-in or configurable regex matchers for common token shapes (e.g. provider API key prefixes, private key blocks) to catch secrets not loaded in the current process environment.
3. **Optional local-only canary substrings:** Short prefix/substring watchers stored strictly outside versioned repos (e.g. user config dir or keyring) for opaque secrets without standard prefixes, supporting either frictionless elision or an early block before adoption.

## In Scope

- [ ] Define the configuration and policy contract for secret-watch sources (env/keyring refs, format matchers, and optional local-only canary list) and action modes (`elide` vs. `block`).
- [ ] Wire the watcher into the `tool_result` and `command_result` boundary before durable journal append and transcript writeback.
- [ ] Ensure redaction/block diagnostics identify which rule/ref fired without echoing the matched secret value.
- [ ] Evaluate false-positive ergonomics (e.g. minimum token length, opt-out/allowlist, canary vs. exact-value precedence).
- [ ] Tests covering `xtrace`/env spills, file-content spills, `elide` vs. `block` modes, and non-leakage in both `events.jsonl` and `session.md`.

## Out of Scope

- Post-hoc scrubbing of already-tainted journals (tracked separately in `261225-durable-taint-driven-journal-scrubber`).
- Storing raw secret values in repo-tracked `.toas/` configuration or journal records.

## Acceptance Criteria

1. Configured env/keyring-referenced secrets and format-matched tokens appearing in tool or command output are automatically elided (or blocked, per policy) before entering `events.jsonl`, `session.md`, or `llm_call` request payloads.
2. Diagnostics and audit records never leak matched secret text.
3. Full `./scripts/check.sh` passes with 100% coverage on new production code.
