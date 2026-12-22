Filed as: 261222-crosslink-help-and-config-discovery-around-limits-bounds-and-spill
FKA:
AKA: crosslink help and config discovery around limits, bounds, and spill
Legacy index:

keywords: active, feature, help, config, discovery, ux

# Crosslink help and config discovery around limits, bounds, and spill

## Intent

Make output/token/timeout limits discoverable from /help and /config show without guessing the word 'spill', with bidirectional crosslinking (up and down) between related help topics.

## Context & Motivation

Operators trying to find output/token/timeout limits should not have to already know TOAS's internal word `spill` (or guess `limits` vs `bounds`). Currently, TOAS splits limit-like settings across three separate topics (`generation`, `execution`/`shell`, and `spill`), and the help catalog in `src/toas/assets/help/config.yaml` and `src/toas/assets/help_catalog.py` neither indexes `limits`/`bounds` as a cross-cutting concept nor provides bidirectional `see_also` links between related topics.

Verified behavior on 2026-12-22 (invoking `render_plain_help`, `render_config_help`, and `resolve_config_help_keys` directly):

| Command | Observed behavior |
| --- | --- |
| `/help limits` | `render_plain_help("limits")` returns `None`; `_handle_help_command` (`src/toas/runtime/operator_command_config_help.py:1176-1192`) raises `ValueError("usage: /help")`. |
| `/help config limits` | No topic/alias matches; falls back to substring search over `key_descriptions` and matches only the 3 keys whose descriptions literally say "Limits" (`generation.max_tokens`, `generation.thinking_budget_tokens`, `shell.assistant_timeout_s`). All `spill.*` keys are missed because they use "threshold", "ceiling", "maximum", or "budget". |
| `/help config bounds` | `spill` has aliases `[spillage, bounded, brake, safety-brake]`, not `bounds`, and no description contains `bounds`. Returns `no matches for 'bounds'` with a hardcoded hint mentioning only `models` or `generation`. |
| `/config show limits` / `/config show bounds` | `_config_key_matches` checks topic IDs/aliases and key name tokens only (never descriptions), so both return `no matching keys`. |

Additionally, the curated `/config show` overview (`src/toas/assets/presentation/config.yaml:80-85`) lists `models|generation|extraction|runtime|execution` in its `next:` block and omits `spill`.

## In Scope

- [x] Add a `see_also` (crosslinking) mechanism to `HelpTopic` / `HelpFacet` in `src/toas/assets/help_catalog.py` and render it in both plain and config help outputs so related topics link to each other both up (to hub/overview topics) and down (to focused topics).
- [x] Add a lightweight `limits` hub topic (or agreed equivalent) in `src/toas/assets/help/config.yaml` that bridges the three limit buckets without dumping every key into one flat `/config show` list: token budgets (`generation`), command timeouts (`execution`/`shell`), and output thresholds/safety brakes (`spill`).
- [x] Decide alias placement for `bounds` (and related terms like `thresholds`/`ceiling`) so `/help bounds`, `/help config bounds`, and `/config show bounds` land somewhere useful.
- [x] Crosslink `generation`, `execution`, and `spill` to each other (and back up to `limits`) via `see_also`.
- [x] Surface `spill` in the curated `/config show` overview `next:` list (`src/toas/assets/presentation/config.yaml`).
- [x] Replace the hardcoded `models or generation` miss hint in `render_config_help` with topic discovery grounded in the loaded catalog.
- [x] Add/update tests covering `/help`, `/help config`, and `/config show` for `limits`, `bounds`, and `spill` crosslinking, and inspect rendered CLI output end-to-end.

## Out of Scope

- Changing any `spill.*`, `generation.*`, or `shell.*` config key names or runtime semantics.
- Making `/config show limits` dump a combined grab-bag of all keys across unrelated sections (keep `/config show` views semantically cohesive).
- Rewriting unrelated help topics outside the crosslinking schema and limits/bounds/spill cluster.

## Acceptance Criteria

1. `/help limits`, `/help config limits`, `/help config bounds`, `/config show limits`, and `/config show bounds` all guide the operator to the relevant `spill`, `generation`, and/or `execution` surfaces without requiring prior knowledge of the word `spill`.
2. Topics support bidirectional `see_also` crosslinking (up to hubs and down/across to related topics), rendered in help output.
3. The curated `/config show` overview includes `spill` in its `next:` navigation.
4. No-match hints in `render_config_help` do not hardcode only `models or generation`.
5. Relevant tests pass and rendered outputs are inspected from an operator perspective.


## Resolution (2026-12-22)

Decided (cycle): `limits` is the navigation hub and `bounds` is an alias;
`thresholds` aliases `spill`, while `ceiling` remains a descriptive key
search in config help to preserve discovery of the precise brake settings.
Topic-level `see_also` links connect the hub and all three focused topics
bidirectionally in both help presentations. The keyless hub's config display
uses the same links for focused live-state navigation and propagates `--flat`
and `--sources`. Bare help and the curated config overview expose the hub.

Verified via fresh offline CLI steps in a scratch workspace: `/help limits`,
`/help bounds`, `/help config bounds`, `/help config spill`, `/config show`,
`/config show limits`, and `/config show bounds --sources` all rendered the
expected links. Following `/config show spill --sources` displayed effective
spill thresholds and their winning sources; the config help miss listed
catalog topic IDs. Scratch session and journal remained empty for the
injected read-only control commands. A separate authored control turn with
`/help limits` and `/config show bounds` produced two inert result views and
exactly one control message, two command requests and two successful command
results in durable history, with no model call or config update. No
configuration semantics changed.

Full `./scripts/check.sh` passed: 5,616 tests, 9 skipped, 100% statement
coverage, 17 acceptance tests, timing, Ruff, mypy, workboard, and design
metrics.

## Release Note

Discover token budgets, shell timeouts, and tool output bounds via `/help limits`
and `/config show limits` (also `bounds`). Related help topics crosslink and
focused live configuration views are accessible directly from the navigation.
